"""Freeze a new TGn-B receiver-training recipe without starting any work."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
PIPELINE = "tgnb_receiver_training_v3"
V2 = ROOT / "results/receiver_aligned_v2_20261007"
ORIGINAL_MODEL = ROOT / "results/iscas2027_full_20261002/suite/models/binary_pc_s1"
DEFAULT_PRETRAINED = V2 / "model/best.pt"
V2_SHA256 = "2d4eedd8d70181b103690041112d6ca6326a540cd9f7958c9ff2b51f9f062076"


def stamp():
    return datetime.now(timezone.utc).isoformat()


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def atomic(path, value):
    path = Path(path)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temp.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")
    temp.replace(path)


def declared_input_files(manifest_path):
    """Bind declared files, never recursively enumerate a raw experiment tree."""
    manifest_path = Path(manifest_path).resolve()
    manifest = load(manifest_path)
    if manifest.get("status") != "completed":
        raise ValueError("Input manifest is not completed: " + str(manifest_path))
    files = {str(manifest_path): sha(manifest_path)}

    def bind(raw, expected=None, *, relative_to=None):
        path = Path(raw)
        base = manifest_path.parent if relative_to is None else relative_to
        path = (path if path.is_absolute() else base / path).resolve()
        digest = sha(path)
        if expected is not None and digest != expected:
            raise ValueError("Input artifact hash differs: " + str(path))
        files[str(path)] = digest

    for field in ("artifacts", "artifacts_sha256"):
        for raw, digest in manifest.get(field, {}).items():
            if not isinstance(digest, str):
                raise ValueError("Manifest artifacts must map paths to SHA256 strings")
            bind(raw, digest)
    if "data_file" in manifest:
        if not manifest.get("data_sha256"):
            raise ValueError("Channel bank requires data_sha256")
        bind(manifest["data_file"], manifest["data_sha256"])
    for packet in manifest.get("packets", []):
        if "iq_file" in packet:
            bind(packet["iq_file"], packet.get("iq_sha256"))
    # Generator source keys are repository-relative; generated artifacts and
    # evidence keys are relative to the manifest that declares them.
    for key in ("source_sha256", "source_hashes"):
        for raw, digest in manifest.get(key, {}).items():
            bind(raw, digest, relative_to=ROOT)
    for raw, digest in manifest.get("evidence_sha256", {}).items():
        bind(raw, digest)
    reference = manifest.get("reference", {})
    if isinstance(reference, dict) and reference.get("path"):
        bind(reference["path"], reference.get("sha256"))
    return files


def source_files(extra=()):
    names = [
        "scripts/prepare_tgnb_receiver_training.py", "scripts/run_tgnb_receiver_training.py",
        "scripts/control_tgnb_receiver_training.ps1", "scripts/evaluate_tgnb_receiver_model.py",
        "scripts/package_tgnb_receiver_model.py",
        "scripts/evaluate_receiver_model.py", "scripts/generate_system_waveforms.py",
        "paper_experiments/tgnb_receiver_data.py", "paper_experiments/receiver_data.py",
        "paper_experiments/receiver_training.py", "paper_experiments/training.py",
        "paper_experiments/models.py", "paper_experiments/data.py",
        "paper_experiments/system_stimuli.py", "paper_experiments/system_waveforms.m",
        "paper_experiments/export_cpp.py", "paper_experiments/cpp_check.py",
        "paper_experiments/cpp_reference.py", "paper_experiments/cpp/runner.cpp",
        "paper_experiments/metrics.py", "paper_experiments/evaluate.py",
        "cesim_min/ce_dpi/ce_core_model.cpp", "cesim_min/ce_dpi/ce_core.h",
        "claude_work/fe_model/rtlfe_batch.py", "claude_work/fe_model/atan_lut.npy",
        "claude_work/fe_model/rot_lut_cos.npy", "claude_work/fe_model/rot_lut_sin.npy",
    ]
    return sorted({(ROOT / name).resolve() for name in names} | {Path(p).resolve() for p in extra})


def protected_files(extra=()):
    """Models plus bounded reports/manifests; excludes recursive receiver raw dumps."""
    selected = set()
    for folder in (ORIGINAL_MODEL, V2 / "model"):
        for name in ("best.pt", "last.pt", "run_config.json", "model_config.json", "data_identity.npz",
                     "summary.json", "history.json", "baseline_validation.json"):
            if (folder / name).is_file(): selected.add(folder / name)
    for run in (V2, ROOT / "results/iscas2027_system_20261005",
                ROOT / "results/iscas2027_system_newmodel200_20261007"):
        for name in ("config.json", "cases.json", "final_audit.json", "preservation_manifest.json",
                     "preserved_campaign_manifest.json", "delivery_verification.json", "public_delivery_audit.json"):
            if (run / name).is_file(): selected.add(run / name)
        for sub in ("evaluation", "report_final", "public_results"):
            folder = run / sub
            if folder.exists(): selected.update(p for p in folder.iterdir() if p.is_file())
        selected.update(run.glob("*.zip"))
    cpp = V2 / "evaluation/cpp_export"
    if cpp.exists(): selected.update(p for p in cpp.iterdir() if p.is_file())
    selected.update(Path(p).resolve() for p in extra)
    return {str(p.resolve()): sha(p) for p in sorted(selected)}


def copy_weight_backups(out, files, protected):
    """Copy explicitly named retained checkpoints into the new run, never move them."""
    result = {}
    folder = Path(out) / "preserved_weights"
    folder.mkdir(exist_ok=False)
    for name, source in files.items():
        source = Path(source).resolve()
        if Path(name).name != name: raise ValueError("Unsafe backup filename")
        digest = protected[str(source)]
        if sha(source) != digest: raise ValueError("Retained checkpoint changed before copy")
        dest = folder / name
        with source.open("rb") as src, dest.open("xb") as target:
            shutil.copyfileobj(src,target)
        if sha(dest) != digest or sha(source) != digest: raise ValueError("Retained checkpoint copy differs")
        result[str(dest.relative_to(out))] = digest
    return result


def prepare(out, *, waveform_manifest, channel_bank, pretrained=DEFAULT_PRETRAINED,
            extra_sources=(), extra_protected=(), device="cuda"):
    out = Path(out).resolve()
    if out.exists(): raise FileExistsError("A new TGn-B run directory is required")
    waveform_manifest, channel_bank, pretrained = map(lambda p: Path(p).resolve(),
                                                     (waveform_manifest, channel_bank, pretrained))
    bank = load(channel_bank)
    if bank.get("model") != "TGn-B" or bank.get("implementation") != "MATLAB WLAN Toolbox wlanTGnChannel":
        raise ValueError("Expected the declared MATLAB TGn-B bank")
    if bank.get("validation", {}).get("passed") is not True:
        raise ValueError("MATLAB TGn-B channel-bank validation must pass")
    if sha(pretrained) != V2_SHA256:
        raise ValueError("This recipe must warm-start the preserved receiver V2 checkpoint")
    if out == ROOT or any(out == p or out in p.parents or p in out.parents for p in (V2, ORIGINAL_MODEL)):
        raise ValueError("New training output overlaps protected models")
    if out in waveform_manifest.parents or out in channel_bank.parents:
        raise ValueError("Input provenance must be prepared independently from the new output")
    inputs = declared_input_files(waveform_manifest)
    inputs.update(declared_input_files(channel_bank))
    upstream = load(pretrained.parent / "run_config.json")
    identity = Path(upstream["data_identity"]["path"])
    if identity.is_absolute() or ".." in identity.parts: raise ValueError("Unsafe upstream identity path")
    identity = pretrained.parent / identity
    if sha(identity) != upstream["data_identity"]["sha256"]: raise ValueError("Upstream identity changed")
    inputs.update({str(pretrained): sha(pretrained), str(identity.resolve()): sha(identity),
                   str((pretrained.parent / "run_config.json").resolve()): sha(pretrained.parent / "run_config.json")})
    sources = source_files(extra_sources)
    source_hashes = {str(p): sha(p) for p in sources}
    protected = protected_files(extra_protected)
    backups = {f"original_binary_pc_s1_{name}": ORIGINAL_MODEL / name for name in ("best.pt","last.pt")}
    backups.update({f"receiver_v2_{name}": V2 / "model" / name for name in ("best.pt","last.pt")})
    for p in backups.values():
        if str(p.resolve()) not in protected: raise FileNotFoundError("Required retained checkpoint: " + str(p))
    if any(Path(p).is_relative_to(out) for p in protected): raise ValueError("Protected path overlaps new output")
    config = {"schema_version": 1, "pipeline": PIPELINE, "created_utc": stamp(), "run_dir": str(out),
        "python": str(Path(sys.executable).resolve()), "python_sha256": sha(sys.executable),
        "samples": {"train": 54000, "val": 6912, "test": 13824},
        "data_seed": 20261009, "snr_grid": list(range(0, 41, 5)),
        "waveform_manifest": str(waveform_manifest), "waveform_sha256": sha(waveform_manifest),
        "channel_bank": str(channel_bank), "channel_bank_sha256": sha(channel_bank),
        "channel_bank_data_sha256": bank["data_sha256"],
        "pretrained": str(pretrained), "pretrained_sha256": sha(pretrained),
        "baseline_checkpoint": str(pretrained), "baseline_sha256": sha(pretrained),
        "identity_sources": {str(identity.resolve()): sha(identity),
            str((ORIGINAL_MODEL / "data_identity.npz").resolve()): sha(ORIGINAL_MODEL / "data_identity.npz")},
        "training": {"epochs": 40, "lr": 0.00005, "batch_size": 128, "seed": 11, "device": device,
            "threads": 2, "eq_weight": 0.1, "stable_weight": 0.05, "eq_tau": 0.05,
            "high_snr_db": 25.0, "residual_factor": 2.0},
        "evaluation": {"bootstrap": 1000, "cpp_max_samples": 128, "cpp_scale": 1.0, "seed": 20261009},
        "source_sha256": source_hashes, "input_sha256": inputs,
        "pause_policy": "Data generator commits its current unit; trainer commits a full epoch. Cancel is terminal for this run and also requests a graceful pause.",
        "scope": "Independent TGn-B receiver-domain fine-tuning using an approximate frontend. No BER/PER run and no replacement of old weights or results."}
    out.mkdir(parents=True, exist_ok=False)
    snapshots = {}
    for p in sources:
        if p.is_relative_to(ROOT): rel = p.relative_to(ROOT)
        else: rel = Path("external") / (sha(p)[:12] + "_" + p.name)
        dest = out / "source_snapshot" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, dest)
        if sha(dest) != source_hashes[str(p)]: raise ValueError("Source changed during freeze")
        snapshots[str(dest.relative_to(out))] = sha(dest)
    config["source_snapshot_sha256"] = snapshots
    backup_files = copy_weight_backups(out,backups,protected)
    atomic(out / "preservation_manifest.json", {"protected_files": protected, "backup_files": backup_files,
        "scope": "Hash-only protection of retained models and bounded scientific reports; no recursive raw dump traversal"})
    config["preservation_manifest_sha256"] = sha(out / "preservation_manifest.json")
    atomic(out / "config.json", config)
    atomic(out / "campaign_progress.json", {"status": "ready", "stage": "ready", "updated_utc": stamp()})
    return config


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", required=True)
    p.add_argument("--waveform-manifest", required=True)
    p.add_argument("--channel-bank", required=True)
    p.add_argument("--pretrained", default=str(DEFAULT_PRETRAINED))
    p.add_argument("--source", action="append", default=[])
    p.add_argument("--protect", action="append", default=[])
    p.add_argument("--device", default="cuda")
    a = p.parse_args(argv)
    config = prepare(a.out, waveform_manifest=a.waveform_manifest, channel_bank=a.channel_bank,
        pretrained=a.pretrained, extra_sources=a.source, extra_protected=a.protect, device=a.device)
    print(json.dumps({"status": "ready", "run_dir": config["run_dir"], "samples": config["samples"]}))


if __name__ == "__main__":
    main()
