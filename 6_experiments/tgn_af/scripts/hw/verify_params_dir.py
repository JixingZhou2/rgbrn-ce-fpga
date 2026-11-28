r"""Verify one six-MEM parameter directory against its exporter manifest.

Task-3 step 2 evidence: confirm that the V3 TGn-B (and later mixed A-F)
parameters directory is complete, matches the frozen exporter's manifest
SHA-256s, and has the ROM depth/width/address layout declared by the fixed RTL
defines.  Optionally compare the word values against another parameters
directory (e.g. the packaged hardware/openwifi-hw-cf2r2/channel_first/model/
params_v3 snapshot) to show purely-formatting differences do not matter.

Usage:
  python -B scripts\hw\verify_params_dir.py --params <dir> --export-manifest <json>
      --label paper_model_v3 --out <json> [--compare-words-to <dir>]
An --out inside the tracked part of the repository (e.g. the recorded
eval/hw_synth records) is refused unless --overwrite-recorded is given.

Exit code 0 when every check passes, 2 otherwise.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
sys.path.append(str(HERE.parents[1]))    # scripts/ (campaign_paths)
import campaign_paths as cp  # noqa: E402
import memutil  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--params", required=True, type=Path)
    parser.add_argument("--export-manifest", required=True, type=Path)
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--compare-words-to", type=Path)
    cp.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    cp.refuse_recorded(parser, args.overwrite_recorded, args.out)

    params_dir = args.params.resolve()
    manifest_path = args.export_manifest.resolve()
    for path, kind in ((params_dir, "dir"), (manifest_path, "file")):
        if not path.is_dir() if kind == "dir" else not path.is_file():
            parser.exit(2, f"verify_params_dir: missing {kind}: {path}\n")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("status") != "PASS":
        parser.exit(2, f"verify_params_dir: manifest status is not PASS\n")

    files = sorted(path.name for path in params_dir.iterdir() if path.is_file())
    memories = {}
    failures = []
    for name, depth, width in memutil.PARAMETER_LAYOUT:
        path = params_dir / name
        if not path.is_file():
            failures.append(f"missing {name}")
            continue
        parsed = memutil.parse_mem(path, depth, width)
        file_sha = memutil.sha256_file(path)
        manifest_key = f"params/{name}"
        manifest_sha = (manifest.get("artifact_sha256") or {}).get(manifest_key)
        comparison = (manifest.get("parameter_comparison") or {}).get(name) or {}
        record = {
            "bytes": parsed["bytes"], "line_count": parsed["line_count"],
            "tokens": parsed["tokens"], "depth": parsed["depth"], "width": parsed["width"],
            "max_address": parsed["max_address"], "word_sha256": parsed["word_sha256"],
            "file_sha256": file_sha,
            "manifest_artifact_sha256": manifest_sha,
            "file_sha256_matches_manifest": file_sha == manifest_sha,
            "manifest_words": comparison.get("words"),
            "manifest_width": comparison.get("width"),
            "manifest_matches_layout": (comparison.get("words") == depth
                                        and comparison.get("width") == width),
        }
        if not record["file_sha256_matches_manifest"]:
            failures.append(f"{name}: file sha256 does not match export manifest")
        if not record["manifest_matches_layout"]:
            failures.append(f"{name}: manifest ROM layout does not match RTL layout")
        if parsed["max_address"] != depth - 1 or parsed["tokens"] != depth:
            failures.append(f"{name}: incomplete address coverage")
        if args.compare_words_to:
            other = args.compare_words_to.resolve() / name
            if not other.is_file():
                failures.append(f"comparison directory missing {name}")
            else:
                other_parsed = memutil.parse_mem(other, depth, width)
                differing = sum(1 for left, right in zip(parsed["words"], other_parsed["words"])
                                if left != right)
                record["compare_words_to"] = memutil.posix(other)
                record["compare_words_differing"] = differing
                record["compare_words_equal"] = differing == 0
                record["compare_other_bytes"] = other_parsed["bytes"]
                record["compare_other_word_sha256"] = other_parsed["word_sha256"]
        memories[name] = record

    bnn_params = params_dir / "bnn_params.json"
    bnn_summary = None
    if bnn_params.is_file():
        document = json.loads(bnn_params.read_text(encoding="utf-8"))
        bnn_summary = {
            "file_sha256": memutil.sha256_file(bnn_params),
            "tag": document.get("tag"),
            "generated": document.get("generated"),
            "architecture": {key: document.get(key) for key in
                             ("NB", "NL", "CH", "NFFT", "K", "KIO", "formats", "dilations")},
            "layer_count": len(document.get("layers") or []),
            "saturated": document.get("saturated"),
        }
        if bnn_summary["saturated"]:
            failures.append("bnn_params.json reports saturation")
    else:
        failures.append("missing bnn_params.json")

    if manifest.get("parameter_word_count") != memutil.PARAMETER_WORDS:
        failures.append("manifest parameter_word_count mismatch")

    document = {
        "schema_version": 1,
        "analysis": "parameters_directory_verification",
        "generated_utc": memutil.utc_now(),
        "label": args.label,
        "parameters_directory": memutil.posix(params_dir),
        "parameters_directory_sha256": memutil.mem_directory_sha256(params_dir),
        "file_list": files,
        "export_manifest": memutil.posix(manifest_path),
        "export_manifest_sha256": memutil.sha256_file(manifest_path),
        "checkpoint": manifest.get("checkpoint"),
        "checkpoint_sha256": manifest.get("checkpoint_sha256"),
        "parameter_word_count": manifest.get("parameter_word_count"),
        "state_tensor_count": manifest.get("state_tensor_count"),
        "saturation_count": manifest.get("saturation_count"),
        "model_config": manifest.get("model_config"),
        "memories": memories,
        "bnn_params_json": bnn_summary,
        "compare_words_to": memutil.posix(args.compare_words_to.resolve()
                                          if args.compare_words_to else None),
        "status": "PASS" if not failures else "FAIL",
        "failures": failures,
        "scope": ("File-level and word-level verification of one six-MEM parameter set against "
                  "the frozen checkpoint exporter's own manifest and the fixed RTL ROM layout. "
                  "No synthesis claim is made by this check."),
    }
    memutil.write_json(args.out.resolve(), document)
    print(json.dumps({"status": document["status"],
                      "label": args.label,
                      "parameters_directory": document["parameters_directory"],
                      "parameter_word_count": document["parameter_word_count"],
                      "checkpoint_sha256": document["checkpoint_sha256"],
                      "failures": failures,
                      "out": memutil.posix(args.out)}, indent=2))
    return 0 if not failures else 2


if __name__ == "__main__":
    raise SystemExit(main())