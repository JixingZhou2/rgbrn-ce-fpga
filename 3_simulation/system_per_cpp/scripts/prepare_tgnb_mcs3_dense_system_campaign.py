"""Prepare independent MCS3 7/9/11/13 dB trials after the base 200-packet run."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
from scripts.prepare_tgnb_receiver_training import atomic, declared_input_files, load, sha, stamp

PIPELINE = "tgnb_mcs3_dense_system_campaign_v1"
SNRS = (7, 9, 11, 13)
V3 = ROOT / "results/receiver_tgnb_v3_20261008"
BASE_RUN = ROOT / "results/iscas2027_system_tgnb_mcs3_200_20261009"


def normalize_methods(specs):
    if not isinstance(specs, dict) or len(specs) != 3:
        raise ValueError("Exactly three explicitly named methods are required")
    result = {}
    for name, raw in specs.items():
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", name):
            raise ValueError("Unsafe method identifier")
        row = dict(raw)
        if type(row.get("mode")) is not int or row["mode"] not in (-1, 0, 1):
            raise ValueError("Methods must declare native -1, LS 0 or BNN 1")
        if not isinstance(row.get("label"), str) or not row["label"].strip():
            raise ValueError("Each method requires an explicit display label")
        if any(not row.get(k) for k in ("checkpoint", "weights", "cpp_report")):
            raise ValueError("Each backend requires bound checkpoint/header/report provenance")
        result[name] = row
    if {name: row["mode"] for name,row in result.items()} != {'ls':0,'original_openwifi':-1,'binary_cpp':1}:
        raise ValueError("The authorized LS, Original openwifi CE and TGn-B V3 methods are required")
    return result


def campaign_plan(*, method_specs, seed=20261012, snrs=SNRS):
    methods = normalize_methods(method_specs)
    if type(seed) is not int or seed != 20261012 or list(map(float, snrs)) != list(map(float, SNRS)):
        raise ValueError("The frozen protocol requires the declared seed and four-SNR grid")
    stages = [dict(stage_index=i + 1, packet_index_start=100 * i,
                   packet_index_stop=100 * (i + 1), packet_count=100) for i in range(2)]
    return dict(seed=seed, snrs=list(map(float, snrs)), methods={k: v["mode"] for k, v in methods.items()},
                stages=stages, batch_size=10, packets_per_snr_per_scenario=200,
                case_count=80, job_count=240, trial_count=2400)


def _sources(extra=()):
    names = ["scripts/prepare_tgnb_mcs3_dense_system_campaign.py", "scripts/run_tgnb_mcs3_dense_system_campaign.py",
             "scripts/control_tgnb_mcs3_dense_system_campaign.ps1", "scripts/validate_tgnb_mcs3_dense_system_launch.py",
             "scripts/verify_tgnb_mcs3_dense_system_campaign.py", "scripts/build_tgnb_mcs3_dense_system_report.py",
             "scripts/verify_newmodel_system_error_campaign.py", "scripts/build_system_error_report.py",
             "scripts/run_system_error_rate.py", "scripts/system_error_rate_backend.py",
             "scripts/system_error_window_guard.py", "scripts/newmodel_guard_evidence.py",
             "scripts/prepare_tgnb_receiver_training.py", "scripts/run_tgnb_receiver_training.py",
             "scripts/prepare_system_error_newmodel.py", "scripts/generate_system_waveforms.py",
             "scripts/prepare_tgnb_mcs3_dense_assets.py",
             "paper_experiments/tgnb_mcs3_dense_stimuli.py", "paper_experiments/system_stimuli.py",
             "paper_experiments/system_error_metrics.py", "paper_experiments/system_waveforms.m",
             "paper_experiments/data.py", "paper_experiments/models.py", "paper_experiments/export_cpp.py",
             "paper_experiments/cpp_reference.py", "paper_experiments/cpp/runner.cpp",
             "cesim_min/ce_dpi/ce_core_model.cpp", "cesim_min/ce_dpi/ce_core.h"]
    names += ["scripts/validate_tgnb_mcs3_system_launch.py", "scripts/prepare_tgnb_mcs3_system_campaign.py",
              "scripts/prepare_tgnb_mcs3_system_assets.py", "paper_experiments/tgnb_mcs3_system_stimuli.py",
              "scripts/verify_tgnb_mcs3_system_campaign.py"]
    for item in [*names, *extra]:
        path = Path(item)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("Sources must be repository-relative")
    return sorted(set([*names, *extra]))


def preservation_files(paths=()):
    """Bounded old models, reports and public results; never recursively scan raw."""
    from scripts.prepare_tgnb_receiver_training import protected_files
    result = protected_files()
    for run in (V3,):
        for folder in (run, run / "model", run / "evaluation", run / "evaluation/cpp_export"):
            if folder.is_dir():
                for path in folder.iterdir():
                    if path.is_file() and path.name not in ("campaign.lock", "control.lock"):
                        result[str(path.resolve())] = sha(path)
    for path in paths:
        path = Path(path).resolve()
        if not path.is_file():
            raise ValueError("Preservation additions must be explicit files")
        result[str(path)] = sha(path)
    return result


def _method_bindings(specs):
    from paper_experiments.export_cpp import verify_export
    from scripts.prepare_system_error_newmodel import validate_double_report
    result = {}
    for name, row in normalize_methods(specs).items():
        record = dict(row)
        for key in ("checkpoint", "weights", "cpp_report"):
            path = Path(record[key]).resolve()
            record[key], record[key + "_sha256"] = str(path), sha(path)
        record["weight_binding"] = verify_export(record["weights"], record["checkpoint"])
        record["cpp_validation"] = validate_double_report(load(record["cpp_report"]),
            checkpoint_sha256=record["checkpoint_sha256"], weights_sha256=record["weights_sha256"])
        record["cpp_validation"]["limitation"] = (
            "This campaign uses the validated C++ double path with INT16 interfaces; "
            "the original FP32 checks are retained separately without changing their outcomes.")
        record.update(cpp_reference_precision="double", network_weights_used=record["mode"] == 1,
            estimator="original_openwifi" if record["mode"] == -1 else "cpp",
            observation_protocol="Native L-LTF plus HT-LTF re-estimation and smoothing" if record["mode"] == -1
                else "Two legacy LTF observations; HT_KEEP=1")
        result[name] = record
    return result


def _waveform_records(path):
    path = Path(path).resolve()
    manifest = load(path)
    if manifest.get("status") != "completed" or len(manifest.get("packets", [])) != 200:
        raise ValueError("Exactly 200 completed independent transmitter records required")
    result = {}
    for record in manifest["packets"]:
        row = dict(record)
        index = row.get("packet_index")
        if index is None:
            try: index = int(row["packet_id"].rsplit("_", 1)[1])
            except (KeyError, ValueError): raise ValueError("Transmitter requires an explicit global packet index")
        if type(index) is not int or index in result or not 0 <= index < 200 or row.get("mcs") != 3:
            raise ValueError("Duplicate/invalid transmitter index or MCS")
        if len(bytes.fromhex(row["psdu_hex"])) != 128 or len(bytes.fromhex(row["payload_hex"])) != 124:
            raise ValueError("This protocol requires 124-byte payload / 128-byte PSDU")
        if row.get("clipped_scalar_count", 0) != 0:
            raise ValueError("Clean transmitter samples clip")
        source = Path(row["iq_file"])
        row["iq_file"] = str((source if source.is_absolute() else path.parent / source).resolve())
        row["packet_index"] = index
        result[index] = row
    if set(result) != set(range(200)) or len({v["psdu_hex"] for v in result.values()}) != 200:
        raise ValueError("All 200 transmitter identities/payloads must be distinct")
    return result


def prepare_tgnb_mcs3_dense_system_campaign(out, *, waveform_manifest, channel_bank, method_specs,
                                 cases_manifest=None, seed=20261012, preserved_paths=(), extra_sources=(), dependency_dirs=()):
    out = Path(out).resolve()
    if out.exists():
        raise FileExistsError("A new independent parent campaign directory is required")
    if cases_manifest is None:
        raise ValueError("Dense preparation requires audited prepared assets, not implicit input generation")
    base_progress=load(BASE_RUN/"campaign_progress.json")
    if (base_progress.get("status")!="completed" or base_progress.get("completed_jobs")!=660 or
        base_progress.get("completed_packet_trials")!=6600):
        raise ValueError("The original MCS3 200-packet campaign must finish before dense preparation")
    base_completion=BASE_RUN/"stages/stage02/stage_completion.json"
    if load(base_completion).get("passed") is not True:
        raise ValueError("Original MCS3 completion evidence is absent")
    dependency_control_dirs=sorted({str(Path(path).resolve()) for path in dependency_dirs})
    for directory in dependency_control_dirs:
        if not Path(directory).is_dir() or Path(directory).is_relative_to(out):
            raise ValueError("Dependency control directories must already exist outside the new run")
    if dependency_halt({"dependency_control_dirs":dependency_control_dirs}):
        raise ValueError("Dependency pause/cancel request blocks preparation")
    plan = campaign_plan(method_specs=method_specs, seed=seed)
    bindings = _method_bindings(method_specs)
    waveform_manifest, channel_bank = Path(waveform_manifest).resolve(), Path(channel_bank).resolve()
    inputs = {**declared_input_files(waveform_manifest), **declared_input_files(channel_bank)}
    records = _waveform_records(waveform_manifest)
    from scripts.prepare_tgnb_mcs3_dense_assets import verify_mcs3_tx_record
    for record in records.values(): verify_mcs3_tx_record(record)
    prepared_cases = None
    if cases_manifest is not None:
        cases_manifest = Path(cases_manifest).resolve()
        asset_manifest=cases_manifest.parent/"manifest.json"
        asset=load(asset_manifest)
        if (asset.get("status")!="completed" or asset.get("test_fixture") is not False or
            asset.get("seed")!=seed or asset.get("noise_namespace")!="tgnb-mcs3-dense-system-v1" or
            asset.get("cases_sha256")!=sha(cases_manifest) or
            asset.get("waveform_manifest_sha256")!=sha(waveform_manifest) or
            asset.get("channel_bank_sha256")!=sha(channel_bank) or
            asset.get("independence_passed") is not True or asset.get("official_filter_passed") is not True):
            raise ValueError("Prepared assets must pass independence and official full-filter audits")
        inputs.update(declared_input_files(asset_manifest))
        prepared_cases = load(cases_manifest)
        if not isinstance(prepared_cases,list) or len(prepared_cases)!=80:
            raise ValueError("Prepared stimulus manifest must contain exactly 80 batches")
        inputs[str(cases_manifest)] = sha(cases_manifest)
        for case in prepared_cases:
            for key in ("stimulus","manifest"):
                path=Path(case[key]).resolve()
                if sha(path)!=case[key+"_sha256"]:raise ValueError("Prepared stimulus artifact changed")
                inputs[str(path)]=case[key+"_sha256"]
    for row in bindings.values():
        for key in ("checkpoint", "weights", "cpp_report"):
            inputs[row[key]] = row[key + "_sha256"]
        sidecar = Path(row["weights"]).with_suffix(".manifest.json")
        inputs[str(sidecar)] = sha(sidecar)
    for path in inputs:
        if Path(path).is_relative_to(out):
            raise ValueError("Inputs may not be located inside the uncreated run")
    from paper_experiments.tgnb_mcs3_dense_stimuli import load_channel_bank, build_case
    from scripts import system_error_rate_backend as backend
    from scripts.system_error_window_guard import apply_guard
    bank = load_channel_bank(channel_bank)
    frozen = {name: sha(ROOT / name) for name in _sources(extra_sources)}
    protected = preservation_files(preserved_paths)
    if any(Path(p).is_relative_to(out) for p in protected):
        raise ValueError("Preserved results must remain outside the new run")
    out.mkdir(parents=True)
    atomic(out / "campaign_progress.json", dict(status="preparing", stage="preparation", updated_utc=stamp()))
    atomic(out / "preservation_manifest.json", dict(protected_files=protected, backup_files={},
        scope="Dense MCS3 trials reuse the same 200 CIRs, PSDUs and clean waveforms; fresh noise and receiver executions; all prior results remain untouched"))
    for name, digest in frozen.items():
        dest = out / "source_snapshot" / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, dest)
        if sha(dest) != digest: raise RuntimeError("Source changed while freezing: " + name)
    backend_paths, guards = {}, {}
    for method, binding in bindings.items():
        worker = out / "backends" / method
        backend.prepare_backend(worker, weights_header=binding["weights"], estimator=binding["estimator"])
        apply_guard(worker)
        receipt = worker / "window_guard.json"
        guards[method] = dict(receipt=str(receipt), receipt_sha256=sha(receipt))
        backend_paths[method] = str(worker)
    stage_cases = {}
    stages = []
    for specification in plan["stages"]:
        index = specification["stage_index"]
        stage = out / "stages" / f"stage{index:02d}"
        stage.mkdir(parents=True)
        cases = []
        for snr in plan["snrs"]:
            for first in range(specification["packet_index_start"], specification["packet_index_stop"], 10):
                indices = list(range(first, first + 10))
                case_id = f"stage{index:02d}_tgn_b_mcs3_dense_snr{snr:g}_b{first // 10:03d}"
                destination = stage / "stimuli" / case_id
                if prepared_cases is None:
                    manifest = build_case(destination, waveform_records=[records[i] for i in indices],
                        snr_db=snr, channel_seed=seed, packet_indices=indices, channel_bank=bank,
                        receiver_reset_samples=20, scenario="tgn_b")
                    manifest_path = destination / "packet_manifest.json"
                else:
                    matches=[c for c in prepared_cases if c["case_id"]==case_id]
                    if len(matches)!=1:raise ValueError("Missing or duplicate prepared case: "+case_id)
                    source=matches[0]
                    if (source.get("stage",source.get("stage_index"))!=index or source["packet_indices"]!=indices or
                        source["snr_db"]!=snr or source["mcs"]!=3 or source["scenario"]!="tgn_b" or source["packet_count"]!=10):
                        raise ValueError("Prepared stimulus does not match frozen cohort plan")
                    manifest_path=Path(source["manifest"]).resolve()
                    manifest=load(manifest_path)
                if len(manifest["packets"]) != 10:
                    raise ValueError("Stimulus must contain ten transmitted trials")
                if [p["packet_index"] for p in manifest["packets"]]!=indices:
                    raise ValueError("Packet manifest indices differ from cohort plan")
                cases.append(dict(case_id=case_id, mcs=3, scenario="tgn_b", snr_db=snr,
                    stimulus=manifest["stimulus_file"], stimulus_sha256=manifest["stimulus_sha256"],
                    manifest=str(manifest_path), manifest_sha256=sha(manifest_path),
                    packet_count=10, stride_samples=manifest["stride_samples"]))
        if Counter(c["snr_db"] for c in cases) != {s: 10 for s in plan["snrs"]}:
            raise RuntimeError("Stage batch budget mismatch")
        atomic(stage / "cases.json", cases)
        stages.append(dict(specification, run_dir=str(stage), cases_sha256=sha(stage / "cases.json")))
        stage_cases[index] = cases
    guard_path = ROOT / "scripts/system_error_window_guard.py"
    common = dict(schema_version=1, pipeline=PIPELINE, seed=seed, snrs=plan["snrs"],
        dependency_control_dirs=dependency_control_dirs,
        methods=plan["methods"], method_labels={k: v["label"] for k, v in bindings.items()},
        method_bindings=bindings, backend_paths=backend_paths, backend_guards=guards,
        batch_size=10, profiles=["tgn_b_nlos"], channel_model="TGn-B", cpp_reference_precision="double",
        waveform_manifest=str(waveform_manifest), waveform_manifest_sha256=sha(waveform_manifest),
        channel_bank=str(channel_bank), channel_bank_sha256=sha(channel_bank),
        channel_bank_data_sha256=load(channel_bank)["data_sha256"],
        prepared_cases_manifest=str(cases_manifest) if cases_manifest is not None else None,
        prepared_cases_manifest_sha256=sha(cases_manifest) if cases_manifest is not None else None,
        input_sha256=inputs, source_sha256=frozen, source_snapshot_sha256=frozen,
        source_snapshot_root=str(out / "source_snapshot"), guard_script=str(guard_path), guard_script_sha256=sha(guard_path),
        isolated_packet_trials=True, receiver_reset_samples=20,
        snr_definition="Received active-packet time-domain SNR; AWGN independent across SNR and shared by methods",
        equal_information="LS/BNN use dual legacy LTF; Original openwifi additionally uses native HT-LTF updates and smoothing",
        base_campaign=str(BASE_RUN),base_config_sha256=sha(BASE_RUN/"config.json"),
        base_completion_sha256=sha(base_completion),
        independent_experiment=dict(reused_old_trials=0, pooled_with_old_results=False,
            paired_prior_mcs3_cir_psdu_clean_waveforms=True,noise_namespace="tgnb-mcs3-dense-system-v1",
            differences=["Added SNR grid 7/9/11/13 dB", "Independent noise seed 20261012",
                         "Fresh full receiver trials; unchanged receiver, CE algorithms and V3 weights"]),
        scope="Full receiver packet error rate includes every transmitted trial; payload BER is conditional on observed aligned bits")
    config = dict(common, run_dir=str(out), created_utc=stamp(),
        python=str(Path(sys.executable).resolve()), python_sha256=sha(sys.executable),
        packets_per_snr_per_scenario=200, scenarios=[dict(scenario="tgn_b", mcs=3, count=200)],
        stages=stages, budget=dict(case_count=80, job_count=240, trial_count=2400),
        preservation_manifest_sha256=sha(out / "preservation_manifest.json"),
        stage_barrier="Strict complete cohort audit and hash-bound cumulative 100/200 report before any later cohort",
        pause_policy="Commit active ten-packet batches then stop; explicit Resume required; Cancel is terminal")
    atomic(out / "config.json", config)
    parent_sha = sha(out / "config.json")
    for specification in stages:
        stage = Path(specification["run_dir"])
        child = dict(deepcopy(common), run_dir=str(stage), parent_run_dir=str(out), parent_config_sha256=parent_sha,
            **{k: v for k, v in specification.items() if k not in ("run_dir", "cases_sha256")},
            packets_per_snr_per_scenario=100, profile_counts={"tgn_b_nlos":100},
            scenarios=[dict(scenario="tgn_b",mcs=3,count=100)], cases_sha256=sha(stage / "cases.json"),
            budget=dict(case_count=40,job_count=120,trial_count=1200))
        atomic(stage / "config.json", child)
        atomic(stage / "campaign_progress.json", dict(status="ready",stage_index=specification["stage_index"],
            updated_utc=stamp(),completed_jobs=0,total_jobs=120,completed_packet_trials=0,total_packet_trials=1200,active={},failures=[]))
    atomic(out / "campaign_progress.json", dict(status="awaiting_preflight",stage="preflight",updated_utc=stamp(),
        completed_stages=0,completed_jobs=0,total_jobs=240,completed_packet_trials=0,total_packet_trials=2400,active={},failures=[]))
    return config


def dependency_halt(config):
    """Read-only stop propagation; stale blocked queue records are not cancellation."""
    paused=False
    for directory in config.get('dependency_control_dirs', []):
        root=Path(directory)
        if any((root/name).exists() for name in ('CANCEL_REQUESTED','CANCELLED_BY_USER.json')):
            return 'cancelled'
        if (root/'PAUSE_REQUESTED').exists():paused=True
        for name in ('campaign_progress.json','queue_progress.json'):
            path=root/name
            if path.is_file():
                status=load(path).get('status')
                if status=='cancelled':return status
                if status=='paused':paused=True
    return 'paused' if paused else None


def validate_recipe(parent):
    parent = Path(parent).resolve()
    cfg = load(parent / "config.json")
    if cfg.get("pipeline") != PIPELINE or Path(cfg["run_dir"]).resolve() != parent:
        raise ValueError("Wrong TGn-B parent recipe")
    if str(Path(sys.executable).resolve()) != cfg["python"] or sha(sys.executable) != cfg["python_sha256"]:
        raise ValueError("Frozen Python executable differs")
    if cfg["budget"] != dict(case_count=80,job_count=240,trial_count=2400):
        raise ValueError("Unexpected experiment budget")
    campaign_plan(method_specs=cfg['method_bindings'], seed=cfg['seed'], snrs=cfg['snrs'])
    if (cfg.get("base_campaign")!=str(BASE_RUN) or cfg.get("base_config_sha256")!=sha(BASE_RUN/"config.json") or
        cfg.get("base_completion_sha256")!=sha(BASE_RUN/"stages/stage02/stage_completion.json")):
        raise ValueError("Base MCS3 completion binding changed")
    for path, digest in cfg["input_sha256"].items():
        if sha(path) != digest: raise ValueError("Frozen input changed: " + path)
    for name, digest in cfg["source_sha256"].items():
        if sha(ROOT / name) != digest or sha(parent / "source_snapshot" / name) != digest:
            raise ValueError("Frozen software changed: " + name)
    if sha(parent / "preservation_manifest.json") != cfg["preservation_manifest_sha256"]:
        raise ValueError("Preservation manifest changed")
    for path, digest in load(parent / "preservation_manifest.json")["protected_files"].items():
        if sha(path) != digest: raise ValueError("Preserved old artifact changed: " + path)
    for row in cfg["stages"]:
        stage = Path(row["run_dir"]).resolve()
        if stage != parent / "stages" / f"stage{row['stage_index']:02d}": raise ValueError("Stage escapes frozen parent")
        child = load(stage / "config.json")
        if (child["parent_config_sha256"] != sha(parent / "config.json") or
            sha(stage / "cases.json") != row["cases_sha256"] or child["cases_sha256"] != row["cases_sha256"]):
            raise ValueError("Stage/parent/case binding differs")
        for key in ("methods","method_labels","method_bindings","backend_paths","backend_guards","source_sha256","input_sha256",
                    "snrs","profiles","channel_model","channel_bank","channel_bank_sha256","waveform_manifest","dependency_control_dirs",
                    "waveform_manifest_sha256","channel_bank_data_sha256","batch_size","seed","source_snapshot_sha256",
                    "source_snapshot_root","guard_script_sha256","guard_script","isolated_packet_trials","receiver_reset_samples"):
            if child[key] != cfg[key]: raise ValueError("Stage protocol differs from parent: " + key)
        for key in ("stage_index","packet_index_start","packet_index_stop","packet_count"):
            if child[key] != row[key]:raise ValueError("Stage index/range differs from parent")
    return cfg


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",required=True); parser.add_argument("--waveform-manifest",required=True)
    parser.add_argument("--channel-bank",required=True); parser.add_argument("--method-specs",required=True)
    parser.add_argument("--cases-manifest")
    parser.add_argument("--seed",type=int,default=20261012); parser.add_argument("--protect",action="append",default=[])
    parser.add_argument("--source",action="append",default=[]);parser.add_argument("--dependency-dir",action="append",default=[])
    args=parser.parse_args(argv)
    result=prepare_tgnb_mcs3_dense_system_campaign(args.out,waveform_manifest=args.waveform_manifest,channel_bank=args.channel_bank,
        method_specs=load(args.method_specs),cases_manifest=args.cases_manifest,seed=args.seed,preserved_paths=args.protect,extra_sources=args.source,dependency_dirs=args.dependency_dir)
    print(result["budget"])


prepare_tgnb_system_campaign = prepare_tgnb_mcs3_dense_system_campaign

if __name__ == "__main__": main()
