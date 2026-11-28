r"""Compare two synthesis-only OOC builds of the fixed CF2 RG-BRN CE core.

Task-3 verification script: re-derives the weight-content-invariance evidence
from two build directories produced by scripts/hw/run_synth_build.ps1, one with
the published TGn-B V3 parameter MEMs and one with mixed TGn A-F parameter MEMs.
Every structural fact is recomputed from the build artifacts (no stored result is
trusted):

  build_result.json   stage/config fields, setup/hold slack, primitive counts
  build_config.json   frozen architecture/clock/profile binding
  source_manifest.json SHA-256 of 14 RTL + 18 XCI + 6 MEM + 3 workflow inputs
  reports/utilization_synth_flat.rpt   flat top-level utilization totals
  reports/timing_synth.rpt             WNS/TNS/WHS/THS summary + worst path
  six MEM files (parameters dirs)      ROM depth/width, words, per-word diffs
  bnn_params.json                      architecture/shape structure

Expected result: exactly the six parameter-MEM contents differ; all RTL/XCI/
workflow hashes, architecture/config fields, resource counts and post-synthesis
timing are identical. Any structural mismatch (different source list, different
bytes, different ROM layout, different architecture/config binding) exits
non-zero.

Usage (repository root):
  python -B 6_experiments\tgn_af\scripts\hw\compare_synth_builds.py \
      --build-a work\tgn_af\hw_synth\synth_v3_tgnb --build-b work\tgn_af\hw_synth\synth_mixed_af \
      --label-a v3_tgnb --label-b mixed_af
Optional --params-a/--params-b override the parameters directories derived from
each build's source_manifest.json. Outputs comparison.json / comparison.csv
(--out-json / --out-csv; default <repo>/work/tgn_af/, git-ignored).  An output
inside the tracked part of the repository (e.g. the recorded eval/hw_synth) is
refused unless --overwrite-recorded is given.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
sys.path.append(str(HERE.parents[1]))    # scripts/ (campaign_paths)
import campaign_paths as cp  # noqa: E402
import memutil  # noqa: E402

BUILD_RESULT_STRUCTURAL = (
    "architecture", "spatial_lanes", "banks_per_lane", "engine_pe",
    "engine_owners", "status", "stage", "period_ns", "synthesis_threads",
)
BUILD_RESULT_RESOURCE = (
    "RAMB18E2", "RAMB36E2", "map_RAM18_equivalents", "DSP48E2",
    "blackbox_count", "LUT_primitives", "FF_primitives",
)
BUILD_RESULT_TIMING = ("setup_slack_ns", "hold_slack_ns")
BUILD_CONFIG_FIELDS = (
    "architecture", "spatial_lanes", "banks_per_lane", "engine_pe",
    "engine_owners", "default_map_RAM18_equivalents", "top", "interface",
    "synthesis_top", "period_ns", "banks", "stage", "mode", "clock_site",
    "io_delay_fraction", "clock_uncertainty_fraction",
    "clock_uncertainty_scope", "hold_uncertainty_model", "false_paths",
    "multicycle_paths", "synthesis_threads",
)
BNN_PARAMS_ARCH_FIELDS = ("NB", "NL", "CH", "NFFT", "K", "KIO", "formats",
                          "dilations", "tone_mask", "lts_sign")
BNN_PARAMS_EXPECTED_DIFFERING = ("tag", "generated", "source_header", "weights_hex")
TIMING_TOLERANCE_NS = 0.005


def classify(a, b, timing=False):
    identical = a == b
    delta = None
    close = identical
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool) and not isinstance(b, bool):
        delta = b - a
        if not identical:
            tolerance = TIMING_TOLERANCE_NS if timing else max(1.0, 0.005 * max(abs(a), abs(b)))
            close = abs(delta) <= tolerance
    classification = "identical" if identical else ("close" if close else "differs")
    return {"value_a": a, "value_b": b, "delta": delta, "identical": identical,
            "close": close, "classification": classification}


def add_row(rows, section, item, a, b, note="", timing=False):
    row = {"section": section, "item": item, **classify(a, b, timing=timing), "note": note}
    rows.append(row)
    return row


def load(path):
    return memutil.load_json(Path(path))


def artifact_sha(path):
    path = Path(path)
    return memutil.sha256_file(path)


def build_config_differences(config_a, config_b):
    return [field for field in BUILD_CONFIG_FIELDS if config_a.get(field) != config_b.get(field)]


def source_manifest_rows(manifest):
    """Index captured-input rows by a stable identity.

    RTL/XCI/workflow rows keep their (absolute) source path, which is the same in
    both builds because both capture the packaged tree.  MEM rows are keyed by
    file name because their source path is the -params directory, and the two
    builds deliberately use different parameter directories.
    """
    rows = {}
    for row in manifest.get("files", []):
        source = str(row.get("source"))
        name = Path(source.replace("\\", "/")).name
        rows[("mem/" + name) if name in mem_source_names() else source] = row
    return rows


def mem_source_names():
    return set(memutil.PARAMETER_FILES)


def verify_manifest_sources(manifest):
    """Re-hash every captured source file at its recorded absolute path.

    Proves that (a) the RTL/XCI/workflow sources the build captured are still the
    byte-identical packaged files, and (b) the six MEM hashes in the captured
    snapshot are exactly the parameter-directory files passed with -params.
    """
    rows = source_manifest_rows(manifest)
    missing, mismatches = [], []
    for key, row in sorted(rows.items()):
        path = Path(str(row.get("source")))
        if not path.is_file():
            missing.append(str(path))
            continue
        if memutil.sha256_file(path) != row.get("source_sha256"):
            mismatches.append(str(path))
    return {"files_checked": len(rows), "missing": missing, "mismatches": mismatches,
            "all_sources_verified": not missing and not mismatches}


def compare_source_manifests(manifest_a, manifest_b, rows):
    rows_a = source_manifest_rows(manifest_a)
    rows_b = source_manifest_rows(manifest_b)
    sources_a, sources_b = set(rows_a), set(rows_b)
    only_a, only_b = sorted(sources_a - sources_b), sorted(sources_b - sources_a)
    common = sorted(sources_a & sources_b)
    differing_source_sha, differing_snapshot_sha, differing_bytes, differing_adapted = [], [], [], []
    unexpected_bytes_diff = []
    mem_differing, mem_identical = [], []
    unexpected_source_diff, unexpected_snapshot_diff = [], []
    for source in common:
        a, b = rows_a[source], rows_b[source]
        name = Path(source).name
        is_mem = name in mem_source_names()
        if a.get("source_sha256") != b.get("source_sha256"):
            differing_source_sha.append(name)
            if is_mem:
                mem_differing.append(name)
            else:
                unexpected_source_diff.append(name)
        elif is_mem:
            mem_identical.append(name)
        if a.get("snapshot_sha256") != b.get("snapshot_sha256"):
            differing_snapshot_sha.append(name)
            # The single capture-adapted header embeds the absolute staging path in
            # CE_PARAM_DIR, so its snapshot hash is expected to differ between runs;
            # MEM snapshots differ because their source content differs.
            if not is_mem and not (a.get("adapted") or b.get("adapted")):
                unexpected_snapshot_diff.append(name)
        if a.get("bytes") != b.get("bytes"):
            differing_bytes.append(name)
            # MEM byte sizes can legitimately differ by a few bytes: the exporter's
            # bnn_snr.mem header comment quotes checkpoint float values, and the
            # capture-adapted header embeds the absolute staging path.
            if not is_mem and not (a.get("adapted") or b.get("adapted")):
                unexpected_bytes_diff.append(name)
        if a.get("adapted") != b.get("adapted"):
            differing_adapted.append(name)
    reverification = {"a": verify_manifest_sources(manifest_a),
                      "b": verify_manifest_sources(manifest_b)}
    structural_ok = (
        not only_a and not only_b
        and len(common) == len(rows_a) == len(rows_b)
        and not unexpected_source_diff
        and not unexpected_snapshot_diff
        and not differing_adapted
        and not unexpected_bytes_diff
        and bool(mem_differing)
        and reverification["a"]["all_sources_verified"]
        and reverification["b"]["all_sources_verified"]
    )
    add_row(rows, "source_manifest", "input_file_count", len(rows_a), len(rows_b))
    add_row(rows, "source_manifest", "rtl_input_count",
            sum(1 for s in sources_a if str(s).replace("\\", "/").split("/")[-1].endswith((".sv", ".vh"))),
            sum(1 for s in sources_b if str(s).replace("\\", "/").split("/")[-1].endswith((".sv", ".vh"))))
    add_row(rows, "source_manifest", "xci_input_count",
            sum(1 for s in sources_a if str(s).endswith(".xci")),
            sum(1 for s in sources_b if str(s).endswith(".xci")))
    add_row(rows, "source_manifest", "mem_input_count",
            sum(1 for s in sources_a if Path(str(s).replace("\\", "/")).name in mem_source_names()),
            sum(1 for s in sources_b if Path(str(s).replace("\\", "/")).name in mem_source_names()))
    add_row(rows, "source_manifest", "workflow_script_count",
            sum(1 for s in sources_a if str(s).endswith(".tcl") or "scripts/" in str(s).replace("\\", "/")),
            sum(1 for s in sources_b if str(s).endswith(".tcl") or "scripts/" in str(s).replace("\\", "/")))
    add_row(rows, "source_manifest", "file_sets_equal", sorted(sources_a) == sorted(sources_b), True,
            note="source path sets compared")
    add_row(rows, "source_manifest", "differing_source_sha256_count",
            len(differing_source_sha), len(differing_source_sha),
            note="source hashes that differ: " + ", ".join(sorted(differing_source_sha))
                 + "; snapshot hashes that differ: " + ", ".join(sorted(differing_snapshot_sha)))
    for name in memutil.PARAMETER_FILES:
        a = next((rows_a[s] for s in common if Path(s).name == name), {})
        b = next((rows_b[s] for s in common if Path(s).name == name), {})
        row = add_row(rows, "source_manifest_mem", name,
                      a.get("source_sha256"), b.get("source_sha256"),
                      note=f"bytes {a.get('bytes')}/{b.get('bytes')}")
        row["identical"] = a.get("source_sha256") == b.get("source_sha256")
        row["classification"] = "identical" if row["identical"] else "expected_value_difference"
    for name in sorted(set(unexpected_source_diff) | set(unexpected_snapshot_diff)):
        add_row(rows, "source_manifest_unexpected", name, "differ", "differ", note="unexpected hash difference")
    parameters_directory = {"a": manifest_a.get("parameters_directory"),
                            "b": manifest_b.get("parameters_directory"),
                            "equal": manifest_a.get("parameters_directory") == manifest_b.get("parameters_directory")}
    return {
        "structural_ok": bool(structural_ok),
        "only_mem_contents_differ": bool(structural_ok
                                         and set(differing_source_sha) <= mem_source_names()),
        "file_sets_equal": sorted(sources_a) == sorted(sources_b),
        "only_in_a": only_a,
        "only_in_b": only_b,
        "common_file_count": len(common),
        "differing_source_sha256": differing_source_sha,
        "differing_snapshot_sha256": differing_snapshot_sha,
        "unexpected_source_differences": unexpected_source_diff,
        "unexpected_snapshot_differences": unexpected_snapshot_diff,
        "differing_bytes": differing_bytes,
        "unexpected_bytes_differences": unexpected_bytes_diff,
        "differing_adapted": differing_adapted,
        "mem_source_hashes_differing": mem_differing,
        "mem_source_hashes_identical": mem_identical,
        "parameters_directory": parameters_directory,
        "source_file_reverification": reverification,
        "a": {"captured_at": manifest_a.get("captured_at"), "output": manifest_a.get("output"),
              "parameters_directory": manifest_a.get("parameters_directory")},
        "b": {"captured_at": manifest_b.get("captured_at"), "output": manifest_b.get("output"),
              "parameters_directory": manifest_b.get("parameters_directory")},
    }


def parse_utilization_flat(path):
    rows = {}
    path = Path(path)
    if not path.is_file():
        return rows
    pattern = re.compile(r"^\|\s*([^|]+?)\s*\|\s*([0-9]+(?:\.[0-9]+)?)\s*\|")
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = pattern.match(line)
        if not match:
            continue
        name, used = match.group(1).strip(), match.group(2).strip()
        if name.lower() in {"site type", "instance", "module"}:
            continue
        value = float(used) if "." in used else int(used)
        rows[name] = value
    return rows


def parse_timing_summary(path):
    result = {"metrics": {}, "worst_paths": [], "design_state": None, "main_clock": None}
    path = Path(path)
    if not path.is_file():
        return result
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    metric_names = ("WNS_ns", "TNS_ns", "TNS_failing_endpoints", "TNS_total_endpoints",
                    "WHS_ns", "THS_ns", "THS_failing_endpoints", "THS_total_endpoints",
                    "WPWS_ns", "TPWS_ns", "TPWS_failing_endpoints", "TPWS_total_endpoints")
    for index, line in enumerate(lines):
        state_match = re.search(r"Design State\s*:\s*(.+?)\s*$", line)
        if state_match and result["design_state"] is None:
            result["design_state"] = state_match.group(1)
        if result["main_clock"] is None and re.search(r"^clk\s*\{", line.strip()):
            result["main_clock"] = line.strip()
        if "WNS(ns)" in line and "WHS(ns)" in line:
            for candidate in lines[index + 1:index + 4]:
                numbers = re.findall(r"-?\d+(?:\.\d+)?", candidate)
                if len(numbers) >= 12:
                    for name, value in zip(metric_names, numbers):
                        result["metrics"][name] = float(value)
                    break
    block = None
    for line in lines:
        match = re.search(r"Slack \((MET|VIOLATED)\)\s*:\s*(-?\d+(?:\.\d+)?)", line)
        if match:
            if block:
                result["worst_paths"].append(block)
            block = {"slack_ns": float(match.group(2)), "status": match.group(1),
                     "delay_type": None, "source": None, "destination": None,
                     "path_group": None, "logic_levels": None, "path_type": None}
            continue
        if block is None:
            continue
        for key, pattern in (("source", r"^\s*Source\s*:\s*(.+)$"),
                             ("destination", r"^\s*Destination\s*:\s*(.+)$"),
                             ("path_group", r"^\s*Path Group\s*:\s*(.+)$"),
                             ("logic_levels", r"^\s*Logic Levels\s*:\s*(.+)$"),
                             ("path_type", r"^\s*Path Type\s*:\s*(.+)$")):
            match = re.match(pattern, line)
            if match and block.get(key) is None:
                block[key] = match.group(1).strip()
        if block.get("path_type") and block.get("delay_type") is None:
            lowered = block["path_type"].lower()
            if lowered.startswith("setup"):
                block["delay_type"] = "max"
            elif lowered.startswith("hold"):
                block["delay_type"] = "min"
    if block:
        result["worst_paths"].append(block)
    for path_block in result["worst_paths"]:
        if path_block["source"]:
            path_block["source"] = re.sub(r"\s+", " ", path_block["source"])[:160]
        if path_block["destination"]:
            path_block["destination"] = re.sub(r"\s+", " ", path_block["destination"])[:160]
    return result


def pick_worst(timing, delay_type):
    for block in timing["worst_paths"]:
        if block.get("delay_type") and delay_type in block["delay_type"].lower():
            return block
    return None


def recursively_shape(value):
    """Structure-only signature: keys and container lengths, leaf values as types."""
    if isinstance(value, dict):
        return {key: recursively_shape(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return ["list", len(value), recursively_shape(value[0]) if value else None]
    if isinstance(value, bool):
        return "bool"
    return "number" if isinstance(value, (int, float)) else "string"


def compare_bnn_params(path_a, path_b, rows):
    doc_a = load(path_a)
    doc_b = load(path_b)
    keys_a, keys_b = set(doc_a), set(doc_b)
    add_row(rows, "bnn_params", "top_level_key_sets_equal", sorted(keys_a) == sorted(keys_b), True)
    arch_equal = {}
    for field in BNN_PARAMS_ARCH_FIELDS:
        equal = doc_a.get(field) == doc_b.get(field)
        arch_equal[field] = equal
        add_row(rows, "bnn_params_arch", field, equal, True,
                note="architecture/shape field must be identical")
    layers_a = doc_a.get("layers") or []
    layers_b = doc_b.get("layers") or []
    layer_key_sets_equal = [sorted(item) for item in layers_a] == [sorted(item) for item in layers_b]
    layer_geometry_equal = len(layers_a) == len(layers_b)
    for entry_a, entry_b in zip(layers_a, layers_b):
        for field in ("L", "block", "conv", "dilations"):
            if entry_a.get(field) != entry_b.get(field):
                layer_geometry_equal = False
    shape_sections = {}
    for section in ("bn_out", "stem", "head", "gate", "layers"):
        shape_sections[section] = recursively_shape(doc_a.get(section)) == recursively_shape(doc_b.get(section))
        add_row(rows, "bnn_params_shape", section, shape_sections[section], True,
                note="container keys/lengths only; numeric values expected to differ")
    add_row(rows, "bnn_params", "layer_count", len(layers_a), len(layers_b))
    add_row(rows, "bnn_params", "layer_key_sets_equal", layer_key_sets_equal, True)
    add_row(rows, "bnn_params", "layer_geometry_equal", layer_geometry_equal, True)
    add_row(rows, "bnn_params", "saturated", doc_a.get("saturated"), doc_b.get("saturated"))
    differing_top = sorted(keys_a & keys_b)
    differing = [key for key in differing_top if doc_a.get(key) != doc_b.get(key)]
    structural_ok = (sorted(keys_a) == sorted(keys_b) and all(arch_equal.values())
                     and all(shape_sections.values()) and layer_key_sets_equal
                     and layer_geometry_equal and len(layers_a) == len(layers_b)
                     and doc_a.get("saturated") == doc_b.get("saturated"))
    return {
        "structural_ok": bool(structural_ok),
        "top_level_keys_equal": sorted(keys_a) == sorted(keys_b),
        "architecture_fields_equal": arch_equal,
        "shape_sections_equal": shape_sections,
        "layer_count": [len(layers_a), len(layers_b)],
        "layer_key_sets_equal": layer_key_sets_equal,
        "layer_geometry_equal": layer_geometry_equal,
        "saturated": [doc_a.get("saturated"), doc_b.get("saturated")],
        "differing_value_fields": differing,
        "expected_differing_value_fields": [f for f in BNN_PARAMS_EXPECTED_DIFFERING if f in differing],
        "tags": [doc_a.get("tag"), doc_b.get("tag")],
    }


def compare_params_dirs(params_a, params_b, rows):
    params_a, params_b = Path(params_a), Path(params_b)
    files_a = {path.name for path in params_a.iterdir() if path.is_file()}
    files_b = {path.name for path in params_b.iterdir() if path.is_file()}
    files_equal = files_a == files_b
    add_row(rows, "params", "file_list_equal", files_equal, True,
            note=";".join(sorted(files_a)))
    structural_ok = files_equal
    mem_rows = {}
    for name, depth, width in memutil.PARAMETER_LAYOUT:
        if name not in files_a or name not in files_b:
            structural_ok = False
            mem_rows[name] = {"missing": True}
            continue
        parsed_a = memutil.parse_mem(params_a / name, depth, width)
        parsed_b = memutil.parse_mem(params_b / name, depth, width)
        differing_words = sum(1 for left, right in zip(parsed_a["words"], parsed_b["words"]) if left != right)
        words_equal = differing_words == 0
        # File byte size is not structural for a MEM: the exporter header comment of
        # bnn_snr.mem quotes checkpoint float constants, whose decimal spelling can
        # change the size by a few bytes.  ROM depth/width, word count and address map
        # are the structural facts.
        layout_equal = all(parsed_a[key] == parsed_b[key]
                           for key in ("line_count", "tokens", "depth", "width", "max_address"))
        bytes_equal = parsed_a["bytes"] == parsed_b["bytes"]
        mem_rows[name] = {
            "depth": depth, "width": width,
            "bytes": [parsed_a["bytes"], parsed_b["bytes"]],
            "line_count": [parsed_a["line_count"], parsed_b["line_count"]],
            "tokens": [parsed_a["tokens"], parsed_b["tokens"]],
            "max_address": [parsed_a["max_address"], parsed_b["max_address"]],
            "word_sha256": [parsed_a["word_sha256"], parsed_b["word_sha256"]],
            "differing_words": differing_words,
            "total_words": depth,
            "differing_word_fraction": round(differing_words / depth, 6),
            "words_identical": words_equal,
            "layout_identical": layout_equal,
            "bytes_identical": bytes_equal,
        }
        structural_ok = structural_ok and layout_equal
        add_row(rows, "params_mem", name, parsed_a["bytes"], parsed_b["bytes"],
                note=f"bytes; lines {parsed_a['line_count']}/{parsed_b['line_count']}; "
                     f"tokens {parsed_a['tokens']}/{parsed_b['tokens']}; "
                     f"max_addr {parsed_a['max_address']}/{parsed_b['max_address']}")
        add_row(rows, "params_mem_words", name + ".differing_words", 0, differing_words,
                note=f"word values differing {differing_words}/{depth} "
                     f"({differing_words / depth:.4%}); layout bytes/lines/tokens/max-address identical: {layout_equal}")
    bnn = None
    if "bnn_params.json" in files_a and "bnn_params.json" in files_b:
        bnn = compare_bnn_params(params_a / "bnn_params.json", params_b / "bnn_params.json", rows)
        structural_ok = structural_ok and bnn["structural_ok"]
    # Every MEM is expected to differ in word values (the two sets are exported from
    # different checkpoints).  A MEM whose values happened to be identical is reported
    # but is not a structural mismatch; the layout/size checks above govern structure.
    all_mems_differ = (len(mem_rows) == len(memutil.PARAMETER_LAYOUT)
                       and all(not row.get("words_identical", False)
                               for row in mem_rows.values() if "words_identical" in row))
    return {
        "structural_ok": structural_ok,
        "all_mems_differ": bool(all_mems_differ),
        "files_equal": files_equal,
        "files_a": sorted(files_a), "files_b": sorted(files_b),
        "memories": mem_rows,
        "bytes_value_dependent_mems": [name for name, row in mem_rows.items()
                                       if row.get("bytes_identical") is False],
        "bnn_params_json": bnn,
        "params_dir_sha256": {"a": memutil.mem_directory_sha256(params_a),
                              "b": memutil.mem_directory_sha256(params_b)},
    }


def build_summary(build_dir, label):
    build_dir = Path(build_dir).resolve()
    summary = {"label": label, "path": memutil.posix(build_dir), "exists": build_dir.is_dir()}
    for name in ("build_result.json", "build_config.json", "source_manifest.json",
                 "map_bram_inventory_synth.json", "map_bram_primitives_synth.tsv",
                 "relocation.json", "reports/utilization_synth_flat.rpt",
                 "reports/utilization_synth.rpt", "reports/timing_synth.rpt",
                 "reports/check_timing_synth.rpt", "synthesized.dcp"):
        path = build_dir / name
        summary[name] = {"exists": path.is_file(),
                         "bytes": path.stat().st_size if path.is_file() else None,
                         "sha256": artifact_sha(path) if path.is_file() else None}
    log = build_dir.parent / "logs" / (label + ".log")
    summary["console_log"] = {"path": memutil.posix(log), "exists": log.is_file(),
                              "bytes": log.stat().st_size if log.is_file() else None}
    if log.is_file():
        text = log.read_text(encoding="utf-8", errors="replace")
        match = re.search(r"Vivado v([0-9.]+) \(64-bit\)", text)
        summary["console_log"]["vivado_version"] = match.group(1) if match else None
        match = re.search(r"CF-BUILD-COMPLETED:.*", text)
        summary["console_log"]["completion_marker"] = match.group(0) if match else None
    record = build_dir.parent / "build_records" / (label + ".json")
    relocation = build_dir / "relocation.json"
    summary["relocation"] = (load(relocation) if relocation.is_file() else None)
    summary["run_record"] = {"path": memutil.posix(record), "exists": record.is_file()}
    if record.is_file():
        document = load(record)
        summary["run_record"].update({key: document.get(key) for key in
                                      ("status", "started_utc", "finished_utc",
                                       "elapsed_seconds", "params_directory",
                                       "staging_out_directory", "final_out_directory")})
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--build-a", required=True, type=Path)
    parser.add_argument("--build-b", required=True, type=Path)
    parser.add_argument("--label-a", default="")
    parser.add_argument("--label-b", default="")
    parser.add_argument("--params-a", type=Path)
    parser.add_argument("--params-b", type=Path)
    parser.add_argument("--out-json", type=Path, default=cp.WORK / "comparison.json",
                        help="default: <repo>/work/tgn_af/comparison.json")
    parser.add_argument("--out-csv", type=Path, default=cp.WORK / "comparison.csv",
                        help="default: <repo>/work/tgn_af/comparison.csv")
    cp.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    cp.refuse_recorded(parser, args.overwrite_recorded, args.out_json, args.out_csv)

    build_a = args.build_a.resolve()
    build_b = args.build_b.resolve()
    label_a = args.label_a or build_a.name
    label_b = args.label_b or build_b.name
    rows = []
    missing = [str(path / "build_result.json") for path in (build_a, build_b)
               if not (path / "build_result.json").is_file()]
    if missing:
        for path in missing:
            print("compare_synth_builds: missing " + path, file=sys.stderr)
        return 1

    result_a = load(build_a / "build_result.json")
    result_b = load(build_b / "build_result.json")
    config_a = load(build_a / "build_config.json")
    config_b = load(build_b / "build_config.json")
    manifest_a = load(build_a / "source_manifest.json")
    manifest_b = load(build_b / "source_manifest.json")

    for field in BUILD_RESULT_STRUCTURAL:
        add_row(rows, "build_result_structural", field, result_a.get(field), result_b.get(field),
                note="must be identical")
    for field in BUILD_RESULT_TIMING:
        add_row(rows, "build_result_timing", field, result_a.get(field), result_b.get(field),
                note="post-synthesis OOC slack (ns)", timing=True)
    for field in BUILD_RESULT_RESOURCE:
        add_row(rows, "build_result_resource", field, result_a.get(field), result_b.get(field))

    for field in BUILD_CONFIG_FIELDS:
        add_row(rows, "build_config", field, config_a.get(field), config_b.get(field),
                note="frozen build binding; must be identical")

    source_comparison = compare_source_manifests(manifest_a, manifest_b, rows)

    params_a = args.params_a.resolve() if args.params_a else None
    params_b = args.params_b.resolve() if args.params_b else None
    if params_a is None or params_b is None:
        def derive(manifest):
            for row in manifest.get("files", []):
                source = row.get("source")
                if source and Path(str(source).replace("\\", "/")).name == "bnn_weights.mem":
                    return Path(source).parent
            return None
        params_a = params_a or derive(manifest_a)
        params_b = params_b or derive(manifest_b)
    params_comparison = None
    if params_a and params_b and params_a.is_dir() and params_b.is_dir():
        params_comparison = compare_params_dirs(params_a, params_b, rows)

    utilization_a = parse_utilization_flat(build_a / "reports" / "utilization_synth_flat.rpt")
    utilization_b = parse_utilization_flat(build_b / "reports" / "utilization_synth_flat.rpt")
    for name in sorted(set(utilization_a) | set(utilization_b)):
        add_row(rows, "utilization_flat", name, utilization_a.get(name), utilization_b.get(name))
    timing_a = parse_timing_summary(build_a / "reports" / "timing_synth.rpt")
    timing_b = parse_timing_summary(build_b / "reports" / "timing_synth.rpt")
    for name in sorted(set(timing_a["metrics"]) | set(timing_b["metrics"])):
        add_row(rows, "timing_metrics", name, timing_a["metrics"].get(name),
                timing_b["metrics"].get(name), timing=True)
    worst = {}
    for delay_type in ("max", "min"):
        block_a = pick_worst(timing_a, delay_type)
        block_b = pick_worst(timing_b, delay_type)
        worst[delay_type] = {"a": block_a, "b": block_b,
                             "identical": block_a == block_b}
        add_row(rows, "worst_path_" + delay_type, "source",
                block_a.get("source") if block_a else None,
                block_b.get("source") if block_b else None)
        add_row(rows, "worst_path_" + delay_type, "destination",
                block_a.get("destination") if block_a else None,
                block_b.get("destination") if block_b else None)
        add_row(rows, "worst_path_" + delay_type, "slack_ns",
                block_a.get("slack_ns") if block_a else None,
                block_b.get("slack_ns") if block_b else None, timing=True)

    structural_rows = [row for row in rows if row["section"] in
                       ("build_result_structural", "build_config")]
    structural_failures = [f"{row['section']}.{row['item']}" for row in structural_rows
                           if not row["identical"]]
    if not source_comparison["structural_ok"]:
        structural_failures.append("source_manifest")
    if params_comparison and not params_comparison["structural_ok"]:
        structural_failures.append("parameters")
    resource_rows = [row for row in rows if row["section"] in
                     ("build_result_resource", "utilization_flat")]
    timing_rows = [row for row in rows if row["section"] in
                   ("build_result_timing", "timing_metrics")]
    resource_diffs = [f"{row['section']}.{row['item']}" for row in resource_rows
                      if not row["identical"]]
    timing_diffs = [f"{row['section']}.{row['item']}" for row in timing_rows
                    if not row["identical"]]
    structural_match = not structural_failures
    evidence_hashes = {}
    for label, build in ((label_a, build_a), (label_b, build_b)):
        evidence_hashes[label] = {}
        for name in ("build_result.json", "build_config.json", "source_manifest.json",
                     "map_bram_inventory_synth.json"):
            path = build / name
            evidence_hashes[label][name] = artifact_sha(path) if path.is_file() else None

    document = {
        "schema_version": 1,
        "analysis": "weight_content_invariance_synthesis_comparison",
        "generated_utc": memutil.utc_now(),
        "labels": [label_a, label_b],
        "builds": {"a": build_summary(build_a, label_a), "b": build_summary(build_b, label_b)},
        "environment": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "python": sys.version.split()[0],
            "cpu_count": os.cpu_count(),
            "hostname": platform.node(),
        },
        "structural_comparison": {
            "match": structural_match,
            "failures": structural_failures,
            "build_result": result_a,
            "build_result_b": result_b,
            "build_config_differences": build_config_differences(config_a, config_b),
        },
        "source_manifest_comparison": source_comparison,
        "parameters_comparison": params_comparison,
        "resource_comparison": {
            "identical": not resource_diffs,
            "differences": resource_diffs,
            "fields": {row["item"]: {"a": row["value_a"], "b": row["value_b"],
                                     "delta": row["delta"], "identical": row["identical"]}
                       for row in resource_rows},
        },
        "timing_comparison": {
            "identical": not timing_diffs,
            "differences": timing_diffs,
            "fields": {row["item"]: {"a": row["value_a"], "b": row["value_b"],
                                     "delta": row["delta"], "identical": row["identical"]}
                       for row in timing_rows},
            "worst_paths": worst,
        },
        "reports": {
            "utilization_flat": {"a": utilization_a, "b": utilization_b},
            "timing_summary": {
                "a": {"design_state": timing_a["design_state"],
                      "main_clock": timing_a["main_clock"],
                      "metrics": timing_a["metrics"]},
                "b": {"design_state": timing_b["design_state"],
                      "main_clock": timing_b["main_clock"],
                      "metrics": timing_b["metrics"]},
            },
        },
        "evidence_sha256": evidence_hashes,
        "verdict": {
            "structural_match": structural_match,
            "only_six_mem_contents_differ": bool(
                source_comparison["only_mem_contents_differ"]
                and set(source_comparison["mem_source_hashes_differing"]) == mem_source_names()
                and not source_comparison["unexpected_source_differences"]
            ),
            "all_six_mem_contents_differ": bool(
                source_comparison["only_mem_contents_differ"]
                and set(source_comparison["mem_source_hashes_differing"]) == mem_source_names()
            ),
            "resource_counts_identical": not resource_diffs,
            "post_synthesis_timing_identical": not timing_diffs,
            "expected_exactly": ("identical RTL/XCI/script source hashes, identical build "
                                 "configuration, identical ROM layout and architecture/shape, "
                                 "exactly the six MEM source hashes differing; resource counts "
                                 "and post-synthesis timing identical (deliverable claim)"),
        },
        "rows": rows,
        "scope": ("Synthesis-only out-of-context comparison of the standalone CF2 CE core. No "
                  "routed/full-board build, no bitstream and no board measurement is compared "
                  "or claimed. Weight values are BRAM ROM initialization, not RTL logic."),
    }
    out_json = args.out_json.resolve()
    out_csv = args.out_csv.resolve()
    memutil.write_json(out_json, document)
    csv_rows = []
    for row in rows:
        csv_row = dict(row)
        for key in ("value_a", "value_b"):
            value = csv_row.get(key)
            if isinstance(value, (dict, list)):
                csv_row[key] = json.dumps(value, sort_keys=True)
        csv_rows.append(csv_row)
    memutil.write_csv(out_csv, ("section", "item", "value_a", "value_b", "delta",
                                "identical", "close", "classification", "note"), csv_rows)

    print(f"compare_synth_builds: {label_a} vs {label_b}")
    print(f"  structural_match          : {structural_match}")
    print(f"  only six MEMs differ      : {document['verdict']['only_six_mem_contents_differ']}")
    print(f"  resource counts identical : {not resource_diffs}")
    print(f"  post-synth timing identical: {not timing_diffs}")
    if structural_failures:
        print("  STRUCTURAL FAILURES: " + ", ".join(structural_failures))
    for row in rows:
        if row["section"] in ("build_result_timing", "build_result_resource"):
            print(f"  {row['section']}.{row['item']}: {row['value_a']} / {row['value_b']}"
                  f"  ({row['classification']})")
    print(f"  json: {out_json}")
    print(f"  csv : {out_csv}")
    return 0 if structural_match else 1


if __name__ == "__main__":
    raise SystemExit(main())