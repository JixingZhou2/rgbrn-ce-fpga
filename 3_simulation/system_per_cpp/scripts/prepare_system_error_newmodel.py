"""Prepare an independent 200-packet receiver campaign; never extend old results.

No simulation starts here. Each new backend receives the shared window guard
before compilation. The separate launcher must call validate_launch first.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import run_system_error_rate as runner
from generate_system_waveforms import generate_waveforms, packet_truth
from paper_experiments.data import PROFILES, file_sha256
from paper_experiments.system_stimuli import build_case

DEFAULT_SNRS = (0, 5, 10, 15, 18, 20, 22, 25, 30, 35, 40)
DEFAULT_PRESERVED = ROOT / "results/iscas2027_system_20261005"
MODEL_RUN = ROOT / "results/receiver_aligned_v2_20261007"
DEFAULT_CHECKPOINT = MODEL_RUN / "model/best.pt"
DEFAULT_WEIGHTS = MODEL_RUN / "evaluation/cpp_export/receiver_checkpoint_weights.h"
DEFAULT_CPP_REPORT = MODEL_RUN / "evaluation/cpp_check/reference_check_51u32q38/report.json"
GUARD_SOURCE = ROOT / "scripts/system_error_window_guard.py"


def newmodel_plan(*, packet_count=200, batch_size=10, seed=20261008, snrs=DEFAULT_SNRS):
    """Pure plan: fixed full batches and explicit unequal six-profile counts."""
    if type(packet_count) is not int or type(batch_size) is not int or packet_count < 6 or batch_size <= 0 or packet_count % batch_size:
        raise ValueError("Positive integer count with no partial final batch required")
    if type(seed) is not int or seed < 0:
        raise ValueError("Independent nonnegative integer seed required")
    levels = [float(s) for s in snrs]
    import math
    if not levels or len(set(levels)) != len(levels) or any(not math.isfinite(s) for s in levels):
        raise ValueError("Unique finite SNR levels required")
    records = [dict(packet_id=f"{scenario}_mcs7_rxv2_{i:04d}", mcs=7, payload_length=124)
               for scenario in ("awgn", "six_profile_mix") for i in range(packet_count)]
    cases = 2 * len(levels) * (packet_count // batch_size)
    return dict(seed=seed, packet_count=packet_count, batch_size=batch_size, snrs=levels,
                methods=dict(runner.METHODS), profile_counts=dict(Counter(PROFILES[i % 6] for i in range(packet_count))),
                waveform_count=len(records), case_count=cases, job_count=cases * 3,
                trial_count=cases * 3 * batch_size, records=records)


def _preserved(parent):
    names = ("config.json", "cases.json", "campaign_progress.json", "final_audit.json",
             "iscas2027_system_results.zip", "public_delivery_audit.json")
    paths = [parent / name for name in names]
    for subdir in ("job_results", "report_final", "public_results"):
        paths += list((parent / subdir).glob("*.*"))
    return {str(p.relative_to(parent)): file_sha256(p) for p in sorted(set(paths)) if p.is_file()}


def _completed_parent(parent):
    parent = Path(parent).resolve()
    config = runner.load(parent / "config.json")
    progress = runner.load(parent / "campaign_progress.json")
    audit = runner.load(parent / "final_audit.json")
    if progress.get("status") != "completed" or not audit.get("passed") or not audit.get("complete"):
        raise ValueError("Preserved baseline campaign must be completed and audited")
    if audit["config_sha256"] != file_sha256(parent / "config.json"):
        raise ValueError("Preserved campaign audit/config binding differs")
    return config


def create_waveforms(out, *, preserved_run=DEFAULT_PRESERVED, **plan_options):
    parent = _completed_parent(preserved_run)
    plan = newmodel_plan(**plan_options)
    if parent["seed"] == plan["seed"]:
        raise ValueError("New experiment requires a new seed")
    old = runner.load(parent["waveform_manifest"])
    return generate_waveforms(out, seed=plan["seed"], packets=plan["records"],
                              reference=old["reference"]["path"], matlab=old["matlab_executable"])


def validate_double_report(report, *, checkpoint_sha256, weights_sha256):
    """Accept only the declared double path; retain the failed float finding."""
    checks = report.get("checks", {})
    required = ("double_pointwise", "int16_io_round_clip_double", "all_predictions_finite")
    if any(checks.get(key) is not True for key in required):
        raise ValueError("Required C++ double numerical checks did not pass")
    if report.get("checkpoint_sha256") != checkpoint_sha256 or report.get("weight_binding", {}).get("weights_sha256") != weights_sha256:
        raise ValueError("C++ validation is bound to another checkpoint/header")
    return dict(precision="double", required_checks={k: checks[k] for k in required},
                full_report_passed=bool(report.get("passed")), original_checks=checks,
                float_check_passed=checks.get("float_aggregate_nmse"),
                limitation="The FP32 aggregate check failed for these weights. This campaign uses C++ double with INT16 I/O; no FP32 equivalence is claimed.",
                samples=report.get("samples"))


def _validated_records(manifest_path, plan, parent_config):
    path = Path(manifest_path).resolve()
    manifest = runner.load(path)
    if manifest.get("status") != "completed" or manifest.get("seed") != plan["seed"]:
        raise ValueError("New transmitter manifest is incomplete or seed differs")
    old = runner.load(parent_config["waveform_manifest"])
    if manifest["reference"] != old["reference"]:
        raise ValueError("Keep the declared transmitter amplitude reference unchanged")
    expected = {p["packet_id"]: p for p in plan["records"]}
    records = manifest["packets"]
    if len(records) != len(expected) or {r["packet_id"] for r in records} != set(expected):
        raise ValueError("Expected exactly the declared fresh packet identities")
    old_ids = {p["packet_id"] for p in old["packets"]}
    old_psdus = {p["psdu_sha256"] for p in old["packets"]}
    if old_ids & set(expected) or old_psdus & {p["psdu_sha256"] for p in records}:
        raise ValueError("New packets overlap the preserved campaign")
    if len({p["psdu_sha256"] for p in records}) != len(records):
        raise ValueError("Duplicate PSDUs inside the new experiment")
    groups = {scenario: {} for scenario in ("awgn", "six_profile_mix")}
    for record in records:
        identity = record["packet_id"]
        truth = packet_truth(expected[identity], plan["seed"])
        if any(record.get(key) != truth[key] for key in ("payload_hex", "psdu_hex", "psdu_sha256", "mcs", "seed")):
            raise ValueError("Transmitter identity/payload does not match the new seeded plan")
        if record["clipped_scalar_count"] != 0 or record["configuration"] != old["packets"][0]["configuration"]:
            raise ValueError("Transmitter configuration differs or noiseless samples clip")
        source = Path(record["iq_file"])
        source = source if source.is_absolute() else path.parent / source
        if file_sha256(source) != manifest["artifacts"][source.name]:
            raise ValueError("New waveform changed since generation")
        scenario = "six_profile_mix" if identity.startswith("six_profile_mix_") else "awgn"
        index = int(identity.rsplit("_", 1)[1])
        groups[scenario][index] = dict(record, iq_file=str(source.resolve()))
    return groups


def prepare_newmodel(out, *, waveforms, preserved_run=DEFAULT_PRESERVED,
                     checkpoint=DEFAULT_CHECKPOINT, weights=DEFAULT_WEIGHTS,
                     cpp_report=DEFAULT_CPP_REPORT, seed=20261008, packet_count=200,
                     batch_size=10, snrs=DEFAULT_SNRS, extra_source_files=()):
    """Prepare new stimuli and three guarded source snapshots, but never compile/run."""
    out, parent = Path(out).resolve(), Path(preserved_run).resolve()
    if out.exists() or out.is_relative_to(parent) or parent.is_relative_to(out):
        raise ValueError("A fresh independent campaign directory is required")
    plan = newmodel_plan(packet_count=packet_count, batch_size=batch_size, seed=seed, snrs=snrs)
    old_config = _completed_parent(parent)
    if plan["seed"] == old_config["seed"]:
        raise ValueError("New experiment must not reuse the old channel/noise seed")
    if list(map(float, old_config["snrs"])) != plan["snrs"]:
        raise ValueError("Expected the existing declared SNR grid")
    preserved = _preserved(parent)
    groups = _validated_records(waveforms, plan, old_config)
    checkpoint, weights, cpp_report = map(lambda p: Path(p).resolve(), (checkpoint, weights, cpp_report))
    checkpoint_sha, weights_sha = file_sha256(checkpoint), file_sha256(weights)
    if checkpoint_sha == old_config["checkpoint_sha256"]:
        raise ValueError("Expected the newly trained receiver-aligned model")
    numerical = validate_double_report(runner.load(cpp_report), checkpoint_sha256=checkpoint_sha, weights_sha256=weights_sha)
    from paper_experiments.export_cpp import verify_export
    binding = verify_export(weights, checkpoint)
    from system_error_window_guard import apply_guard
    source_files = ["scripts/run_system_error_rate.py", "scripts/system_error_rate_backend.py",
                    "scripts/generate_system_waveforms.py", "paper_experiments/system_stimuli.py",
                    "paper_experiments/system_waveforms.m", "paper_experiments/system_error_metrics.py",
                    "paper_experiments/data.py", "paper_experiments/models.py", "paper_experiments/export_cpp.py",
                    "scripts/prepare_system_error_newmodel.py", "scripts/system_error_window_guard.py"]
    source_files += list(extra_source_files)
    if any(Path(name).is_absolute() or ".." in Path(name).parts for name in source_files):
        raise ValueError("Source snapshot entries must be workspace-relative paths without '..'")
    hashes = {name: file_sha256(ROOT / name) for name in dict.fromkeys(source_files)}
    out.mkdir(parents=True)
    runner.save(out / "campaign_progress.json", dict(status="preparing", updated_utc=runner.utc(), completed_jobs=0))
    runner.save(out / "preserved_campaign_manifest.json", dict(run_dir=str(parent), files=preserved,
                scope="Read-only preservation audit; no old trial is reused or pooled with this independent campaign"))
    for name, digest in hashes.items():
        destination = out / "source_snapshot" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, destination)
        if file_sha256(destination) != digest:
            raise RuntimeError("Source changed during preparation: " + name)
    cases, counts = [], Counter()
    for snr in plan["snrs"]:
        for scenario, records in sorted(groups.items()):
            for first in range(0, packet_count, batch_size):
                indices = list(range(first, first + batch_size))
                case_id = f"{scenario}_mcs7_snr{snr:g}_b{first // batch_size:03d}".replace(".", "p").replace("-", "m")
                directory = out / "stimuli" / case_id
                manifest = build_case(directory, waveform_records=[records[i] for i in indices],
                                      snr_db=snr, channel_seed=seed, packet_indices=indices, scenario=scenario)
                if manifest["clipped_components"]:
                    raise ValueError("Input clipping detected; retain evidence and review rather than renormalize")
                for packet in manifest["packets"]:
                    counts[scenario, snr, packet["profile"]] += 1
                cases.append(dict(case_id=case_id, mcs=7, scenario=scenario, snr_db=snr,
                                  stimulus=manifest["stimulus_file"], stimulus_sha256=manifest["stimulus_sha256"],
                                  manifest=str(directory / "packet_manifest.json"), manifest_sha256=file_sha256(directory / "packet_manifest.json"),
                                  packet_count=batch_size, stride_samples=manifest["stride_samples"]))
    for (scenario, snr, profile), count in counts.items():
        if count != (packet_count if scenario == "awgn" else plan["profile_counts"][profile]):
            raise RuntimeError("Profile budget does not match the frozen plan")
    guards = {}
    for method, mode in plan["methods"].items():
        worker = out / "backends" / method
        runner.backend.prepare_backend(worker, weights_header=weights,
                                       estimator="original_openwifi" if mode == -1 else "cpp")
        receipt = apply_guard(worker)
        receipt_path = worker / "window_guard.json"
        if not receipt_path.is_file():
            raise RuntimeError("Guard must persist an immutable window_guard.json receipt")
        guards[method] = dict(receipt=str(receipt_path), receipt_sha256=file_sha256(receipt_path))
    config = dict(schema_version=1, created_utc=runner.utc(), revision=1, seed=seed, snrs=plan["snrs"],
                  methods=plan["methods"], packets_per_snr_per_scenario=packet_count, batch_size=batch_size,
                  profiles=list(PROFILES), profile_counts=plan["profile_counts"],
                  profile_allocation="Index modulo six: 34,34,33,33,33,33 for 200; report actual denominators, not an exactly equal mixture.",
                  waveform_manifest=str(Path(waveforms).resolve()), waveform_manifest_sha256=file_sha256(waveforms),
                  checkpoint=str(checkpoint), checkpoint_sha256=checkpoint_sha, weights=str(weights), weights_sha256=weights_sha,
                  weight_binding=binding, cpp_reference_precision="double", cpp_validation=numerical,
                  cpp_validation_report=str(cpp_report), cpp_validation_report_sha256=file_sha256(cpp_report),
                  isolated_packet_trials=True, receiver_reset_samples=20,
                  receiver="Existing complete openOFDM receiver, shared initial-window guard, native original CE or C++ double CE substitution",
                  equal_information="LS and BNN use two legacy LTF observations with HT_KEEP=1; Original openwifi CE retains native HT-LTF re-estimation and smoothing. Different observation protocols are explicit.",
                  snr_definition="Received active-packet time-domain SNR, not standalone active-tone NMSE SNR",
                  scenarios=[dict(mcs=7, scenario=s, count=packet_count) for s in sorted(groups)],
                  independent_experiment=dict(preserved_run=str(parent), reused_old_trials=0, pooled_with_old_results=False,
                                              rationale="New receiver-aligned weights and shared synchronization guard; independent 200-packet experiment with fresh PSDUs, CIRs and noise"),
                  source_sha256=hashes, source_snapshot_sha256=dict(hashes), backend_guards=guards,
                  guard_script=str(GUARD_SOURCE), guard_script_sha256=file_sha256(GUARD_SOURCE),
                  launch_dependencies=["Three guarded backend receipts/source hashes match", "Double precision weight binding passed; FP32 failure retained",
                                       "Shared guard reproduction and known-input bridge validation passed", "New model full-receiver clean and finite-input preflight passed"],
                  budget={k: plan[k] for k in ("waveform_count", "case_count", "job_count", "trial_count")})
    runner.save(out / "cases.json", cases)
    config["cases_sha256"] = file_sha256(out / "cases.json")
    runner.save(out / "config.json", config)
    if _preserved(parent) != preserved:
        raise RuntimeError("Preserved baseline evidence changed during preparation")
    runner.save(out / "preparation_audit.json", dict(passed=True, config_sha256=file_sha256(out / "config.json"),
                old_files_unchanged=len(preserved), waveform_id_disjoint=True, psdu_disjoint=True,
                source_inputs_clipped=0, profile_counts=plan["profile_counts"], **config["budget"]))
    runner.save(out / "campaign_progress.json", dict(status="ready", updated_utc=runner.utc(), completed_jobs=0,
                completed_packet_trials=0, total_jobs=plan["job_count"], total_packet_trials=plan["trial_count"]))
    return config


def validate_launch(run_dir):
    """Read-only launch gate; refuses missing backends so unguarded fallback cannot run.

    Root's acceptance artifact must bind config_sha256 and guard_script_sha256,
    set passed=true and checks.shared_guard_validation / new_model_preflight to
    true, and reference their evidence files in evidence_sha256 {absolute:sha}.
    """
    out = Path(run_dir).resolve()
    cfg = runner.load(out / "config.json")
    if cfg.get("cpp_reference_precision") != "double" or cfg.get("independent_experiment", {}).get("reused_old_trials") != 0:
        raise ValueError("Expected independent double-precision experiment")
    plan = newmodel_plan(packet_count=cfg["packets_per_snr_per_scenario"], batch_size=cfg["batch_size"], seed=cfg["seed"], snrs=cfg["snrs"])
    budget_keys = ("waveform_count", "case_count", "job_count", "trial_count")
    if cfg["methods"] != plan["methods"] or cfg["profile_counts"] != plan["profile_counts"] or cfg["budget"] != {k: plan[k] for k in budget_keys}:
        raise ValueError("Frozen budget/method/profile declarations differ")
    for field in ("checkpoint", "weights", "waveform_manifest", "cpp_validation_report", "guard_script"):
        if file_sha256(cfg[field]) != cfg[field + "_sha256"]:
            raise ValueError("Changed launch input: " + field)
    if file_sha256(out / "cases.json") != cfg["cases_sha256"]:
        raise ValueError("Changed frozen cases")
    cases = runner.load(out / "cases.json")
    if len(cases) != plan["case_count"] or len({c["case_id"] for c in cases}) != len(cases):
        raise ValueError("Missing or duplicate cases")
    expected_groups = {(scenario, snr): plan["packet_count"] // plan["batch_size"]
                       for scenario in ("awgn", "six_profile_mix") for snr in plan["snrs"]}
    if dict(Counter((c["scenario"], c["snr_db"]) for c in cases)) != expected_groups or any(c["packet_count"] != plan["batch_size"] or c["mcs"] != 7 for c in cases):
        raise ValueError("Cases do not match declared full-batch budgets")
    for source, digest in cfg["source_sha256"].items():
        if file_sha256(ROOT / source) != digest or file_sha256(out / "source_snapshot" / source) != digest:
            raise ValueError("Changed frozen implementation: " + source)
    validate_double_report(runner.load(cfg["cpp_validation_report"]), checkpoint_sha256=cfg["checkpoint_sha256"], weights_sha256=cfg["weights_sha256"])
    for method, mode in cfg["methods"].items():
        worker = out / "backends" / method
        backend = runner.load(worker / "backend.json")
        guard_record = cfg["backend_guards"][method]
        if Path(guard_record["receipt"]).resolve() != worker / "window_guard.json" or file_sha256(guard_record["receipt"]) != guard_record["receipt_sha256"]:
            raise ValueError("Changed or misplaced guard receipt: " + method)
        receipt = runner.load(guard_record["receipt"])
        if receipt.get("guard_source_sha256") != cfg["guard_script_sha256"]:
            raise ValueError("Backend uses a different guard implementation: " + method)
        if receipt.get("guard_algorithm_id") != "initial_fft_history_window_v2" or backend.get("window_guard", {}).get("sha256") != guard_record["receipt_sha256"]:
            raise ValueError("Backend guard identity/receipt is not bound: " + method)
        if backend["configuration"].get("receiver_window_guard") != receipt["guard_algorithm_id"] or backend["configuration"].get("four_state_fft_ltf_checks") is not True:
            raise ValueError("Guard or four-state input checks missing: " + method)
        expected_patches = {worker / "source/verilog/sync_long.v", worker / "source/verilog/dot11_tb.v"}
        if {Path(row["path"]).resolve() for row in receipt["patched_files"]} != expected_patches:
            raise ValueError("Incomplete guard/monitor source receipt: " + method)
        for row in receipt["patched_files"]:
            path = Path(row["path"]).resolve()
            if not path.is_relative_to(worker / "source") or file_sha256(path) != row["after_sha256"]:
                raise ValueError("Guarded receiver source changed: " + method)
        for row in backend["sources"]:
            if file_sha256(row["snapshot"]) != row["snapshot_sha256"]:
                raise ValueError("Backend source integrity failure: " + method)
        if backend.get("estimator", "cpp") != ("original_openwifi" if mode == -1 else "cpp"):
            raise ValueError("Backend estimator differs: " + method)
        header = backend["weights"].get("compiled_snapshot") or backend["weights"].get("provenance_snapshot")
        if backend["weights"]["source_sha256"] != cfg["weights_sha256"] or not header or file_sha256(header) != cfg["weights_sha256"]:
            raise ValueError("Backend header differs: " + method)
        if mode == -1 and (backend["weights"].get("used") is not False or backend["configuration"].get("dpi_linked") is not False):
            raise ValueError("Original CE must not use C++ weights or DPI")
        if mode != -1 and backend["configuration"]["CE_arithmetic"] != "C++ double with INT16 interfaces":
            raise ValueError("Backend is not the declared double implementation")
    acceptance = runner.load(out / "launch_acceptance.json")
    if acceptance.get("passed") is not True or acceptance.get("config_sha256") != file_sha256(out / "config.json") or acceptance.get("guard_script_sha256") != cfg["guard_script_sha256"]:
        raise ValueError("Missing or stale launch acceptance binding")
    if any(acceptance.get("checks", {}).get(k) is not True for k in ("shared_guard_validation", "new_model_preflight")):
        raise ValueError("Required independent receiver checks did not pass")
    evidence = acceptance.get("evidence_sha256", {})
    if not evidence or any(file_sha256(path) != digest for path, digest in evidence.items()):
        raise ValueError("Acceptance evidence is absent or changed")
    return dict(passed=True, config_sha256=file_sha256(out / "config.json"), planned_jobs=plan["job_count"], planned_trials=plan["trial_count"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("plan", "waveforms", "prepare", "validate-launch"))
    parser.add_argument("--out")
    parser.add_argument("--preserved-run", default=str(DEFAULT_PRESERVED))
    parser.add_argument("--waveforms")
    parser.add_argument("--seed", type=int, default=20261008)
    parser.add_argument("--count", type=int, default=200)
    parser.add_argument("--batch-size", type=int, default=10)
    parser.add_argument("--checkpoint", default=str(DEFAULT_CHECKPOINT))
    parser.add_argument("--weights", default=str(DEFAULT_WEIGHTS))
    parser.add_argument("--cpp-report", default=str(DEFAULT_CPP_REPORT))
    parser.add_argument("--extra-source", action="append", default=[])
    args = parser.parse_args(argv)
    options = dict(seed=args.seed, packet_count=args.count, batch_size=args.batch_size)
    if args.action == "plan":
        result = newmodel_plan(**options)
        result.pop("records")
    elif not args.out:
        parser.error("--out is required")
    elif args.action == "waveforms":
        result = create_waveforms(args.out, preserved_run=args.preserved_run, **options)
        result = {"status": result["status"], "packets": len(result["packets"])}
    elif args.action == "validate-launch":
        result = validate_launch(args.out)
    else:
        if not args.waveforms:
            parser.error("--waveforms is required")
        result = prepare_newmodel(args.out, waveforms=args.waveforms, preserved_run=args.preserved_run,
                                  checkpoint=args.checkpoint, weights=args.weights, cpp_report=args.cpp_report,
                                  extra_source_files=args.extra_source, **options)
        result = result["budget"]
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
