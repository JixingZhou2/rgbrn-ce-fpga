r"""Export one RG-BRN checkpoint to the six RTL parameter MEMs (task-3).

Runs the frozen upstream one-call exporter exactly as the RTL co-simulation flow
does, as a subprocess so the frozen repository is never written to:

    <frozen-repo>/3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py
        --checkpoint <model.pt> --out <fresh-export-directory>

The exporter validates the checkpoint architecture (binary/PC/64ch/7block/
circular/mixed dilation), quantizes it with the fixed RTL formats, writes
normalized_checkpoint.pt, ce_core_weights_s16mr_pc.h, params/ (six bnn_*.mem,
bnn_params.json, ce_core_params_fx.h) and export_manifest.json.

This wrapper then copies the build-relevant parameters directory to
    <out-root>/params_<label>/
(six MEMs + bnn_params.json + ce_core_params_fx.h, i.e. exactly the file list of
the arch-evidence V3 parameters directory) and writes a provenance record
    <out-root>/params_<label>_provenance.json
binding checkpoint SHA-256 -> export manifest SHA-256 -> every MEM SHA-256 and
the per-MEM ROM layout facts.  <out-root> defaults to <repo>/work/tgn_af/hw_synth
(git-ignored); a folder inside the tracked part of the repository (such as the
recorded eval/hw_synth) is refused unless --overwrite-recorded is given, and
existing outputs are never replaced.

Usage (Python 3.11+ with torch/numpy), from the repository root:
  python -B 6_experiments/tgn_af/scripts/hw/export_params.py \
      --checkpoint 2_training/checkpoints/tgn_af/mixed_af/best.pt --label mixed_af

Exit code 0 on PASS, 2 on any validation/export failure.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve()
CAMPAIGN_ROOT = HERE.parents[2]          # 6_experiments/tgn_af
DEFAULT_REPO = CAMPAIGN_ROOT.parents[1]  # repository root

sys.path.insert(0, str(HERE.parent))
sys.path.append(str(HERE.parents[1]))    # scripts/ (campaign_paths)
import campaign_paths as cp  # noqa: E402  (re-run output folders, refusal of the tracked tree)
import memutil  # noqa: E402  (local helper module, no third-party imports)

EXPORTER = "3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--checkpoint", required=True, type=Path)
    parser.add_argument("--label", required=True)
    parser.add_argument("--out-root", type=Path, default=cp.HW_OUT,
                        help="output folder (default: <repo>/work/tgn_af/hw_synth)")
    parser.add_argument("--repo", type=Path, default=DEFAULT_REPO)
    parser.add_argument("--timeout", type=int, default=3600)
    cp.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    cp.refuse_recorded(parser, args.overwrite_recorded, args.out_root)

    checkpoint = args.checkpoint.resolve()
    out_root = args.out_root.resolve()
    repo = args.repo.resolve()
    exporter = repo / EXPORTER
    label = args.label
    for path, kind in ((checkpoint, "file"), (exporter, "file")):
        if kind == "file" and not path.is_file():
            parser.exit(2, f"export_params: missing required file: {path}\n")
    if (repo / "2_training" / "paper_experiments" / "models.py").is_file() is False:
        parser.exit(2, f"export_params: not the frozen RG-BRN repository: {repo}\n")

    export_dir = out_root / "exports" / label
    params_dir = out_root / f"params_{label}"
    provenance_path = out_root / f"params_{label}_provenance.json"
    for path in (export_dir, params_dir, provenance_path):
        if path.exists():
            parser.exit(2, f"export_params: refusing to overwrite existing path: {path}\n")
    export_dir.parent.mkdir(parents=True, exist_ok=True)

    checkpoint_sha256 = memutil.sha256_file(checkpoint)
    command = [sys.executable, "-B", str(exporter),
               "--checkpoint", str(checkpoint), "--out", str(export_dir)]
    environment = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    import os
    environment = dict(os.environ, **environment)
    print("export_params: " + " ".join(command), flush=True)
    completed = subprocess.run(command, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=args.timeout, cwd=str(repo),
                               env=environment)
    stdout_log = out_root / "exports" / f"{label}_exporter.stdout.json"
    stderr_log = out_root / "exports" / f"{label}_exporter.stderr.txt"
    stdout_log.write_text(completed.stdout, encoding="utf-8", newline="\n")
    stderr_log.write_text(completed.stderr, encoding="utf-8", newline="\n")
    if completed.returncode != 0:
        print(completed.stdout[-4000:], file=sys.stderr)
        print(completed.stderr[-4000:], file=sys.stderr)
        parser.exit(2, f"export_params: upstream exporter failed with exit code "
                       f"{completed.returncode}; see {stderr_log}\n")

    manifest_path = export_dir / "export_manifest.json"
    if not manifest_path.is_file():
        parser.exit(2, f"export_params: exporter did not write {manifest_path}\n")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") != "PASS":
        parser.exit(2, f"export_params: exporter manifest status is not PASS: "
                       f"{manifest.get('status')!r}\n")
    if manifest.get("parameter_word_count") != memutil.PARAMETER_WORDS:
        parser.exit(2, f"export_params: parameter_word_count "
                       f"{manifest.get('parameter_word_count')} != {memutil.PARAMETER_WORDS}\n")
    if not manifest.get("matches_canonical_parameters"):
        # Informational only: the mixed-A-F checkpoint is expected to differ from
        # the shipped canonical parameters; the architecture checks above are what
        # gate this export.
        print("export_params: note: does not match the shipped canonical params "
              "(expected for a non-paper checkpoint)", flush=True)

    source_params = export_dir / "params"
    params_dir.mkdir(parents=True, exist_ok=False)
    memory_records = {}
    for name, depth, width in memutil.PARAMETER_LAYOUT:
        source = source_params / name
        if not source.is_file():
            parser.exit(2, f"export_params: exporter did not write {source}\n")
        parsed = memutil.parse_mem(source, depth, width)
        target = params_dir / name
        shutil.copyfile(source, target)
        if memutil.sha256_file(target) != memutil.sha256_file(source):
            parser.exit(2, f"export_params: copy verification failed for {target}\n")
        memory_records[name] = {
            "bytes": parsed["bytes"], "line_count": parsed["line_count"],
            "tokens": parsed["tokens"], "depth": depth, "width": width,
            "max_address": parsed["max_address"],
            "word_sha256": parsed["word_sha256"],
            "file_sha256": memutil.sha256_file(target),
        }
    for name in memutil.NON_MEMORY_PARAMETER_FILES:
        source = source_params / name
        if not source.is_file():
            parser.exit(2, f"export_params: exporter did not write {source}\n")
        shutil.copyfile(source, params_dir / name)

    bnn_params = json.loads((params_dir / "bnn_params.json").read_text(encoding="utf-8"))
    provenance = {
        "schema_version": 1,
        "analysis": "checkpoint_to_rtl_parameter_mem_export",
        "generated_utc": memutil.utc_now(),
        "label": label,
        "checkpoint": memutil.posix(checkpoint),
        "checkpoint_sha256": checkpoint_sha256,
        "checkpoint_bytes": checkpoint.stat().st_size,
        "exporter": memutil.posix(exporter),
        "exporter_sha256": memutil.sha256_file(exporter),
        "exporter_repo": memutil.posix(repo),
        "command": command,
        "exit_code": completed.returncode,
        "stdout_log": memutil.posix(stdout_log),
        "stderr_log": memutil.posix(stderr_log),
        "export_dir": memutil.posix(export_dir),
        "export_manifest": memutil.posix(manifest_path),
        "export_manifest_sha256": memutil.sha256_file(manifest_path),
        "parameters_dir": memutil.posix(params_dir),
        "parameters_dir_sha256": memutil.mem_directory_sha256(params_dir),
        "parameter_word_count": manifest["parameter_word_count"],
        "state_tensor_count": manifest["state_tensor_count"],
        "saturation_count": manifest["saturation_count"],
        "model_config": manifest["model_config"],
        "matches_canonical_parameters": manifest["matches_canonical_parameters"],
        "bnn_params_tag": bnn_params.get("tag"),
        "bnn_params_format": {key: bnn_params.get(key) for key in
                              ("NB", "NL", "CH", "NFFT", "K", "KIO", "formats")},
        "memories": memory_records,
        "environment": {"python": sys.version.split()[0], "platform": sys.platform},
        "scope": ("Parameter-only export with the frozen upstream exporter; no training data, "
                  "no RTL source or packaged parameter file is modified. The mixed A-F "
                  "checkpoint is expected to differ from the shipped canonical parameters; "
                  "only the fixed RTL ROM layout/format is asserted identical."),
    }
    memutil.write_json(provenance_path, provenance)

    summary = {
        "status": "PASS",
        "label": label,
        "checkpoint_sha256": checkpoint_sha256,
        "export_manifest_sha256": provenance["export_manifest_sha256"],
        "parameters_dir": provenance["parameters_dir"],
        "parameters_dir_sha256": provenance["parameters_dir_sha256"],
        "provenance": memutil.posix(provenance_path),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())