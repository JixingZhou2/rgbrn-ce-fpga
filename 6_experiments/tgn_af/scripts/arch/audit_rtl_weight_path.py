"""Audit how the channel-first RTL consumes the exported network parameters.

Answers, with file:line citations and SHA-256 bindings:
  * which generated artifacts change when weight values change
  * which RTL sources / configurations / constraints do not change
  * whether any runtime weight-load path (AXI, register file, DMA) exists
  * whether cycle counts can depend on weight values (control-structure scan)
  * whether a bitstream rebuild is required (weights are ROM init constants)
  * what measured evidence already exists and what is NOT proven

This is a static audit plus artifact inspection. It runs no synthesis,
implementation or simulation, and it does not modify the frozen repository.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import common

# Signals assigned from arithmetic in each module: a control condition that
# references one of them would make cycle counts data-dependent. The sets are
# deliberately explicit (reviewed against the RTL) so the scan cannot hide a
# data dependence behind a name heuristic.
DATA_SIGNALS = {
    "cf_binary_pe.sv": {
        "a_o", "activated_value", "activated_sum", "u4", "z3", "shifted5", "shifted6",
        "product2", "affine_sum", "affine_shift", "residual_sum", "slope_product6",
        "mism", "mism_m", "mism_0", "mism_p", "p1", "negative_value", "gamma_scaled",
    },
    "cf_backend.sv": {
        "h", "h_value", "delta", "f", "head_sum", "tree", "combined", "base_product_r",
        "base_product_i", "gb_product_r", "gb_product_i", "gb_r", "gb_i", "head_f",
        "head_gb_r", "head_gb_i",
    },
    "cf_frontend.sv": {
        "xn_data", "stem_data", "rms", "reciprocal", "base_r", "base_i", "noise", "snr",
        "gate", "xsum", "x_store", "column_fifo", "stem_x", "stem_x_q", "h1r", "h1i", "h2r", "h2i",
    },
    "cf_block_shared.sv": {
        "w_even_slot", "w_odd_slot", "aff_even_slot", "aff_odd_slot", "act_even_slot",
        "act_odd_slot", "w_even", "w_odd", "aff_even", "aff_odd", "act_even", "act_odd",
        "pe_activation", "pe_sign", "next_sign", "pe_column", "source_sign",
        "partial_activation", "partial_sign", "window", "local_tap_m", "local_tap_0", "local_tap_p",
    },
    "ce_cf_accelerator.sv": {"h", "head_h", "out_h", "context_map", "front_context", "map_rd_lane_data"},
    "ce_snr_pc.sv": {"rom", "snr", "g", "noise", "xsum", "acc"},
    "ce_bnn_layers.sv": {"a", "y", "x", "w", "h", "acc", "product", "sum"},
    "ce_bnn_prepost.sv": {"x", "y", "a", "f", "h", "product", "sum", "acc"},
}

# Lines that pin the fixed arithmetic/pipeline structure (used for the report).
CITATIONS = (
    ("rtl/cf_binary_pe.sv", "Eight-stage binary PE", "fixed pipeline latency: 8 register stages"),
    ("rtl/cf_binary_pe.sv", "valid_pipe <= {valid_pipe[6:0],v_i}", "valid pipeline is the only token timing; no data-dependent stall"),
    ("rtl/cf_binary_pe.sv", "wire [6:0] mism_m = pop64(weight_i[63:0] ^ a_m)", "binary weights enter as sign bits through XOR"),
    ("rtl/cf_binary_pe.sv", "p1 <= 10'sd192-$signed({1'b0,mism,1'b0})", "conv result is a fixed-width popcount difference, not a multiply"),
    ("rtl/cf_binary_pe.sv", "affine_shift = affine_sum >>> (16-FA)", "fixed right shift; the only weight-derived scale is per-output-channel in aff_rom"),
    ("rtl/cf_block_shared.sv", "$readmemh({`CE_PARAM_DIR,\"bnn_weights.mem\"},w_rom)", "weights load at elaboration into a constant-address ROM"),
    ("rtl/cf_block_shared.sv", "requests==48 && responses==48 && accepted_writes==32 && acknowledgements==32", "fixed iteration counts per convolution"),
    ("rtl/cf_block_shared.sv", "localparam integer TD1=", "tap shifts are elaboration-time constants from the dilation lists"),
    ("rtl/cf_frontend.sv", "input_bin == 63", "fixed normalization scan count"),
    ("rtl/cf_frontend.sv", "ack_count == 64", "fixed stem column count"),
    ("rtl/cf_backend.sv", "request_count < 68", "fixed backend read count"),
    ("rtl/cf_backend.sv", "output_count == 63", "fixed backend output count"),
    ("rtl/cf_backend.sv", "six-stage balanced tree", "fixed head reduction pipeline"),
    ("rtl/cf_bram.sv", "Real Vivado Block Memory Generator instances", "activation maps use BMG IP; weight ROMs do not"),
    ("rtl/arithmetic/ce_core_rtl_defs.vh", "`define CE_ROM_W", "ROM depth is a compile-time constant"),
    ("rtl/arithmetic/ce_core_rtl_defs.vh", "`define CE_FX_ACT", "fixed-point formats are compile-time constants"),
)

OPTIONAL_NEXT_STEPS = (
    {
        "action": "OOC synthesis rebuild with the second weight MEM set",
        "command": "4_fpga/rebuild_core_synth.ps1 -Params <new-params-dir>",
        "estimated_cost": "about 61 min for one OOC synthesis, measured on the packaging host "
                          "(4_fpga/VALIDATION.md: 23:29:07-00:30:23); a full route/bitstream adds hours",
        "what_it_would_prove": "whether LUT/FF/DSP counts and post-synthesis setup slack are bit-identical "
                               "or only near-identical for the second weight set",
    },
    {
        "action": "XSim co-simulation of both parameter sets on the retained frames",
        "command": "3_simulation/rtl_cosim/run_rtl_sim.py --checkpoint <second-checkpoint> --frames 12",
        "estimated_cost": "about 5 min per parameter set (measured 278.6 s during packaging)",
        "what_it_would_prove": "identical per-frame cycle/latency counts and protocol behaviour with different "
                               "weight values (empirical cycle-count invariance)",
    },
    {
        "action": "Routed board implementation with the second weight set",
        "command": "4_fpga/rebuild_board.ps1",
        "precondition": "put the six bnn_*.mem files of the second weight set into hardware/openwifi-hw-cf2r2/ip/"
                        "openofdm_rx/verilog/bnn_params (the script has no -Params option)",
        "estimated_cost": "hours per build; needs ZCU102 board files and the AMD Viterbi IP licence",
        "what_it_would_prove": "post-route WNS/WHS equality at 200 MHz for the second weight set",
    },
)


def strip_verilog_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


def strip_nonsynth(text: str) -> str:
    marker = chr(96)
    return re.sub(marker + "ifndef SYNTHESIS.*?" + marker + "endif", "", text, flags=re.S)


def line_of(text: str, index: int) -> int:
    return text[:index].count("\n") + 1


def matching_paren(text: str, start: int) -> int:
    depth = 0
    for index in range(start, len(text)):
        if text[index] == "(":
            depth += 1
        elif text[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def extract_conditions(text: str):
    """Extract every procedural if(...)/case(...) condition with its line number."""
    conditions = []
    for match in re.finditer(r"\b(if|case)\s*\(", text):
        start = match.end() - 1
        stop = matching_paren(text, start)
        if stop < 0:
            continue
        condition = re.sub(r"\s+", " ", text[start + 1:stop]).strip()
        conditions.append({"line": line_of(text, start), "kind": match.group(1), "condition": condition})
    return conditions


def eval_constant(raw: str):
    """Evaluate a Verilog integer constant such as (14*64*3) without eval surprises."""
    text = raw.strip()
    try:
        return int(text, 0)
    except ValueError:
        pass
    if re.fullmatch(r"[0-9()+\-*/\s]+", text):
        try:
            return int(eval(text, {"__builtins__": {}}, {}))  # noqa: S307 - digits/operators only
        except Exception:  # noqa: BLE001 - fall through to float/string
            pass
    try:
        return float(text)
    except ValueError:
        return text


def parse_defines(path: Path) -> dict:
    marker = chr(96)
    defines = {}
    for match in re.finditer(marker + r"define\s+(CE_[A-Z0-9_]+)\s+([^\r\n/]+)", path.read_text(encoding="utf-8")):
        defines[match.group(1)] = eval_constant(match.group(2))
    return defines


def find_rtl_root(repo: Path, override: str = "") -> Path:
    if override:
        return Path(override).resolve()
    candidates = [
        repo / "3_simulation/rtl_cosim/openwifi-hw-cf2r2/channel_first",
        repo / "hardware/openwifi-hw-cf2r2/channel_first",
    ]
    for candidate in candidates:
        if (candidate / "rtl" / "cf_pkg.sv").is_file():
            return candidate.resolve()
    raise SystemExit("channel_first RTL tree not found; pass --rtl-root")


def inventory(root: Path) -> dict:
    keep = []
    for name in sorted(common.RTL_ACTIVE_FILES):
        path = root / name
        keep.append({"file": name, "present": path.is_file(),
                     "sha256": common.sha256_file(path) if path.is_file() else None,
                     "bytes": path.stat().st_size if path.is_file() else None})
    xci = sorted((root / "ip").glob("*/*.xci"))
    scripts = []
    for name in ("build.tcl", "capture_build_sources.py", "cf2_shared_config.py",
                 "export_synth_for_board.tcl", "implement_board.tcl", "cf2_board_sources.py",
                 "cf2_parameter_layout.py", "create_ip.tcl"):
        path = root / "scripts" / name
        if path.is_file():
            scripts.append({"file": "scripts/" + name, "sha256": common.sha256_file(path),
                            "bytes": path.stat().st_size})
    return {
        "rtl_files": keep,
        "rtl_file_count": len(keep),
        "ip_xci_count": len(xci),
        "ip_xci_sha256": [common.sha256_file(path) for path in xci],
        "scripts": scripts,
        "param_dirs": {
            name: {"path": common.posix(root / "model" / name),
                   "files": {file_name: common.sha256_file(root / "model" / name / file_name)
                             for file_name, _, _ in common.PARAMETER_LAYOUT
                             if (root / "model" / name / file_name).is_file()}}
            for name in ("params_v3", "params_v6", "params")
            if (root / "model" / name).is_dir()
        },
    }


def readmemh_sites(root: Path) -> list:
    """Every $readmemh that loads network parameters, with file:line and target array."""
    pattern = re.compile(r"\$readmemh\s*\(\s*\{\s*" + chr(96) + r"CE_PARAM_DIR\s*,\s*\"([^\"]+)\"\s*\}\s*,\s*(\w+)\s*\)")
    sites = []
    for name in common.RTL_ACTIVE_FILES:
        path = root / name
        if not path.is_file():
            continue
        raw_text = path.read_text(encoding="utf-8")
        text = strip_verilog_comments(raw_text)
        for match in pattern.finditer(text):
            line = line_of(text, match.start())
            before = text[:match.start()]
            inside_initial = bool(re.search(r"initial\s+begin", before.split("endmodule")[-1]))
            sites.append({"file": name, "line": line, "mem_file": match.group(1),
                          "target_array": match.group(2),
                          "inside_initial_block": inside_initial})
    return sites


PARAMETER_ROM_ARRAYS = ("w_rom", "rs_rom", "act_rom", "aff_rom", "fp_rom")


def rom_declarations(root: Path) -> list:
    """The constant-address parameter ROM arrays declared in the active RTL."""
    declarations = []
    pattern = re.compile(r"logic\s*\[(\d+):0\]\s*(\w+)\s*\[0:\s*([^\]]+)\];")
    for name in common.RTL_ACTIVE_FILES:
        path = root / name
        if not path.is_file():
            continue
        text = strip_verilog_comments(path.read_text(encoding="utf-8"))
        for match in pattern.finditer(text):
            if match.group(2) not in PARAMETER_ROM_ARRAYS:
                continue
            declarations.append({"file": name, "line": line_of(text, match.start()),
                                 "array": match.group(2), "element_bits": int(match.group(1)) + 1,
                                 "depth_expression": match.group(3).strip()})
    return declarations


def extract_ports(header: str) -> list:
    """All port identifiers from a module header, including comma-grouped pins."""
    text = strip_verilog_comments(header)
    ports = []
    for part in re.split(r"\b(?:input|output|inout)\b", text)[1:]:
        part = part.split(";")[0]
        part = re.sub(r"^\s*(?:logic|wire|reg)?\s*", "", part)
        part = re.sub(r"^\s*\[[^\]]*\]\s*", "", part)
        for token in part.split(","):
            match = re.match(r"^\s*([A-Za-z_]\w*)", token)
            if match and match.group(1) not in {"logic", "wire", "reg", "input", "output", "inout"}:
                ports.append(match.group(1))
    return ports


def runtime_load_path(root: Path, repo: Path) -> dict:
    """Prove there is no runtime write/load port for the parameter ROMs."""
    rom_names = ("w_rom", "rs_rom", "act_rom", "aff_rom", "fp_rom")
    writes = []
    interfaces = []
    for name in common.RTL_ACTIVE_FILES:
        path = root / name
        if not path.is_file():
            continue
        text = strip_verilog_comments(path.read_text(encoding="utf-8"))
        for rom in rom_names:
            for match in re.finditer(r"\b" + rom + r"\s*\[[^\]]*\]\s*<=?", text):
                prefix = text[max(0, match.start() - 200):match.start()]
                in_initial = "initial" in prefix.split("endmodule")[-1]
                writes.append({"file": name, "line": line_of(text, match.start()), "rom": rom,
                               "inside_initial": in_initial})
        for match in re.finditer(r"\b(s_axi|axi_|AXI|axil|cfg_|load_en|wr_en|wea)\b", text):
            interfaces.append({"file": name, "line": line_of(text, match.start()),
                               "token": match.group(1)})
    top_ports = {}
    for top in ("ce_cf_stream.sv", "ce_cf_accelerator.sv"):
        path = root / "rtl" / top
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        start = text.find("module " + top.split(".")[0])
        stop = text.find(");", start)
        pins = extract_ports(text[start:stop])
        top_ports[top] = {
            "ports": pins,
            "port_count": len(pins),
            "weight_or_config_ports": [pin for pin in pins
                                       if re.search(r"weight|param|rom|cfg|axi", pin)],
        }
    adapter_candidates = (
        root.parent / "ip" / "openofdm_rx" / "verilog" / "ce_core_cf_adapter.sv",
        repo / "hardware/openwifi-hw-cf2r2/ip/openofdm_rx/verilog/ce_core_cf_adapter.sv",
    )
    adapter_info = None
    for adapter in adapter_candidates:
        if not adapter.is_file():
            continue
        text = adapter.read_text(encoding="utf-8")
        start = text.find("module ce_core_cf_adapter")
        stop = text.find(");", start)
        pins = extract_ports(text[start:stop])
        adapter_info = {"file": common.posix(adapter),
                        "ports": pins,
                        "port_count": len(pins),
                        "weight_or_config_ports": [pin for pin in pins
                                                   if re.search(r"weight|param|rom|cfg|axi", pin)],
                        "mode_guard": "initial if(MODE!==2) $fatal -> fixed-point mode only"}
        break
    return {
        "rom_array_writes": writes,
        "rom_array_writes_outside_initial": [row for row in writes if not row["inside_initial"]],
        "write_like_tokens_outside_roms": interfaces,
        "top_level_ports": top_ports,
        "receiver_adapter": adapter_info,
        "runtime_weight_load_path_exists": bool([row for row in writes if not row["inside_initial"]]),
        "evidence": (
            "The only assignment to the five parameter arrays is the elaboration-time $readmemh in an "
            "initial block. The streaming top and the accelerator expose no address/data write port for "
            "weights or configuration; the only write path in the core is the activation-map BMG write "
            "port in cf_bram.sv (.wea(we)), which stores feature maps, not parameters."
        ),
    }


def control_independence(root: Path) -> dict:
    """Scan every control condition for a dependency on an arithmetic data signal."""
    modules = []
    total_conditions = 0
    data_dependent = []
    for name in common.RTL_ACTIVE_FILES:
        path = root / name
        if not path.is_file():
            continue
        text = strip_nonsynth(strip_verilog_comments(path.read_text(encoding="utf-8")))
        conditions = extract_conditions(text)
        data_signal_names = DATA_SIGNALS.get(Path(name).name, set())
        module_rows = []
        for condition in conditions:
            identifiers = set(re.findall(r"[A-Za-z_]\w*", condition["condition"]))
            hit = sorted(identifiers & data_signal_names)
            module_rows.append({**condition, "data_signal_dependencies": hit})
            if hit:
                data_dependent.append({"file": name, **condition, "data_signals": hit})
        total_conditions += len(module_rows)
        if module_rows:
            modules.append({"file": name, "condition_count": len(module_rows), "conditions": module_rows})
    # Numeric comparisons that drive datapath multiplexers rather than sequencing.
    numeric_muxes = []
    for name in common.RTL_ACTIVE_FILES:
        path = root / name
        if not path.is_file():
            continue
        text = strip_nonsynth(strip_verilog_comments(path.read_text(encoding="utf-8")))
        for match in re.finditer(r"\(([^()]*[<>][^()]*)\)\s*\?", text):
            expression = re.sub(r"\s+", " ", match.group(1)).strip()
            if re.search(r"[A-Za-z_]\w*\s*[<>]", expression):
                numeric_muxes.append({"file": name, "line": line_of(text, match.start()),
                                      "condition": expression})
        for match in re.finditer(r"\bcase\s*\(([^()]*)\)", text):
            expression = re.sub(r"\s+", " ", match.group(1)).strip()
            numeric_muxes.append({"file": name, "line": line_of(text, match.start()),
                                  "condition": "case(" + expression + ")"})
    # Fixed iteration counts: control conditions containing an integer literal.
    fixed_counts = []
    for module in modules:
        for condition in module["conditions"]:
            literals = re.findall(r"(?:==|!=|<=|>=|<|>)\s*(\d+)", condition["condition"])
            if literals:
                fixed_counts.append({"file": module["file"], "line": condition["line"],
                                     "condition": condition["condition"],
                                     "integer_constants": [int(value) for value in literals]})
    return {
        "method": ("Textual scan of every procedural if/case condition in the active RTL after removing "
                   "comments and simulation-only blocks; each condition is tested against an explicit "
                   "per-module set of arithmetic data signals. This is not a formal cone-of-influence proof."),
        "condition_count_total": total_conditions,
        "modules_scanned": len(modules),
        "control_conditions": modules,
        "data_dependent_control_conditions": data_dependent,
        "data_dependent_control_condition_count": len(data_dependent),
        "numeric_datapath_selections": numeric_muxes,
        "fixed_iteration_counts": fixed_counts,
        "conclusion": ("No control condition depends on a weight or activation value. The only numeric "
                       "comparisons in the datapath (RPReLU sign select, saturating add) choose which value "
                       "is registered; validity/token timing is driven exclusively by the valid pipeline, "
                       "handshakes and fixed counters."),
    }


def weight_consumption(root: Path) -> dict:
    """How the binary PE consumes a weight word: sign bits only, no magnitude."""
    path = root / "rtl/cf_binary_pe.sv"
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    evidence = []
    for needle in ("pop64(weight_i", "192-$signed", "valid_pipe <= "):
        for index, line in enumerate(lines, start=1):
            if needle in line:
                evidence.append({"line": index, "text": line.strip()})
                break
    magnitude_uses = [{"line": index, "text": line.strip()}
                      for index, line in enumerate(lines, start=1)
                      if "weight_i" in line and "pop64" not in line
                      and not re.search(r"\b(input|output)\b", line)]
    return {
        "weight_bits_consumed_per_tap": 64,
        "taps_per_layer": 3,
        "weight_word_bits": 192,
        "weight_magnitude_used_in_datapath": bool(magnitude_uses),
        "weight_magnitude_uses": magnitude_uses,
        "sign_only_evidence": evidence,
        "per_output_scale_source": "bnn_affine.mem (alpha folded with BatchNorm), one scale/bias per output channel",
        "explanation": ("A 64-bit weight word is XORed with the 64-bit activation bitmap and reduced to a "
                        "popcount mismatch; p1 = 192 - 2*mism is a fixed-width integer. Weight magnitude is "
                        "not used by the convolution at all: the real-valued mean|w| scale is stored once per "
                        "output channel in bnn_affine.mem, so changing a weight value can only change a sign "
                        "bit or a per-channel scale constant, never the datapath structure."),
    }


def build_flow_evidence(root: Path) -> dict:
    """How the build binds parameter MEMs without editing RTL or constraints."""
    build_tcl = root / "scripts" / "build.tcl"
    capture = root / "scripts" / "capture_build_sources.py"
    board_sources = root / "scripts" / "cf2_board_sources.py"
    evidence = {}
    if build_tcl.is_file():
        text = build_tcl.read_text(encoding="utf-8", errors="replace")
        evidence["build_tcl"] = {
            "sha256": common.sha256_file(build_tcl),
            "params_option": bool(re.search(r"dict get \$opts -params", text)),
            "params_option_lines": [line.strip() for line in text.splitlines()
                                    if "params" in line.lower() and ("opts" in line or "capture" in line)][:6],
            "generated_constraints": "timing.xdc is generated from the clock period/clock site options only",
        }
    if capture.is_file():
        text = capture.read_text(encoding="utf-8")
        evidence["capture_build_sources"] = {
            "sha256": common.sha256_file(capture),
            "snapshot_inputs": "14 active RTL files + 18 XCI + 6 MEMs + 3 workflow scripts",
            "mem_names_line": next((line.strip() for line in text.splitlines()
                                    if "memory_names = (" in line), None),
            "adaptation": "only CE_PARAM_DIR is rewritten to the private params snapshot; RTL logic is unchanged",
        }
    if board_sources.is_file():
        text = board_sources.read_text(encoding="utf-8")
        evidence["cf2_board_sources"] = {
            "sha256": common.sha256_file(board_sources),
            "parameter_dir_line": next((line.strip() for line in text.splitlines()
                                        if "parameters = cf.parent" in line), None),
            "word_hash_check": "words_sha256" in text,
            "binding": "board project copies the six MEMs and verifies per-MEM canonical word hashes",
        }
    return evidence


def frozen_manifest_check(repo: Path) -> dict:
    script = repo / "verify_manifest.py"
    if not script.is_file():
        return {"available": False}
    completed = subprocess.run([sys.executable, "-B", str(script)], cwd=repo,
                               capture_output=True, text=True, timeout=300)
    output = (completed.stdout + completed.stderr).strip()
    match = re.search(r"checked\s+(\d+)\s+files:\s+(\d+)\s+mismatched,\s+(\d+)\s+missing", output)
    result = {"available": True, "exit_code": completed.returncode,
              "output": output.splitlines()[-1] if output else ""}
    if match:
        checked, mismatched, missing = (int(value) for value in match.groups())
        result.update({"checked_files": checked, "mismatched": mismatched, "missing": missing,
                       "frozen_repository_unmodified": completed.returncode == 0
                                                       and mismatched == 0 and missing == 0})
    return result


def workspace_evidence(workspace: Path, repo: Path) -> dict:
    """Optional development-workspace evidence (existing builds; no new build is run)."""
    if workspace is None:
        return {"available": False, "path": None,
                "note": "no research workspace given (--workspace-root / RGBRN_WS); optional evidence skipped"}
    hardware = workspace / "openwifi-hw-cf2r2" / "channel_first"
    if not hardware.is_dir():
        return {"available": False, "path": common.posix(hardware)}
    result = {"available": True, "path": common.posix(hardware)}
    rtl = hardware / "rtl"
    files = sorted(path.relative_to(rtl).as_posix() for path in rtl.rglob("*")
                   if path.is_file() and path.suffix in (".sv", ".vh"))
    result["rtl_files"] = {name: common.sha256_file(rtl / name) for name in files}
    result["rtl_file_count"] = len(files)
    builds = {}
    for label, rel in (("ooc_synthesis", "project/c1/build_result.json"),
                       ("routed_board", "project/r1/board_result.json")):
        path = hardware / rel
        if path.is_file():
            builds[label] = {"path": common.posix(path), "sha256": common.sha256_file(path),
                             "result": json.loads(path.read_text(encoding="utf-8"))}
    result["existing_builds"] = builds
    weight_sets = {}
    try:
        candidates = sorted(hardware.glob("*/cf_config/params/bnn_weights.mem"))
        candidates += sorted(hardware.glob("project/*/*/params/bnn_weights.mem"))
        candidates += sorted(hardware.glob("validation/*/params/bnn_weights.mem"))
        for path in candidates[:40]:
            words = common.parse_mem(path, 2688, 64)
            weight_sets[common.posix(path.relative_to(hardware))] = common.memory_words_sha256(words, 64)
    except OSError:
        pass
    result["workspace_weight_sets_detected"] = weight_sets
    # Classify each detected workspace weight set against the two shipped snapshots.
    shipped = {}
    for label, rel in (("params_v3", "hardware/openwifi-hw-cf2r2/channel_first/model/params_v3"),
                       ("params_v6", "hardware/openwifi-hw-cf2r2/channel_first/model/params_v6")):
        directory = repo / rel
        if not directory.is_dir():
            continue
        shipped[label] = {
            "raw_bnn_weights_sha256": common.sha256_file(directory / "bnn_weights.mem"),
            "canonical_bnn_weights_sha256": common.memory_words_sha256(
                common.parse_mem(directory / "bnn_weights.mem", 2688, 64), 64),
        }
    classification = {}
    for relative, canonical in weight_sets.items():
        matches = [label for label, record in shipped.items()
                   if record["canonical_bnn_weights_sha256"] == canonical]
        classification[relative] = matches or ["unmatched-development-snapshot"]
    result["workspace_weight_set_classification"] = classification
    result["shipped_parameter_baselines"] = shipped
    # Parameter snapshot captured by the OOC synthesis build that fed the routed board core.
    ooc_params = hardware / "project" / "c1" / "source" / "params"
    if ooc_params.is_dir():
        snapshot = {}
        for name in ("bnn_weights.mem",):
            raw = common.sha256_file(ooc_params / name)
            canonical = common.memory_words_sha256(common.parse_mem(ooc_params / name, 2688, 64), 64)
            snapshot[name] = {
                "raw_sha256": raw, "canonical_words_sha256": canonical,
                "matches_shipped_raw": [label for label, record in shipped.items()
                                        if record["raw_bnn_weights_sha256"] == raw],
                "matches_shipped_canonical": [label for label, record in shipped.items()
                                              if record["canonical_bnn_weights_sha256"] == canonical],
            }
        result["ooc_synthesis_parameter_snapshot"] = snapshot
    netlist_export = hardware / "project" / "n2" / "source_manifest.json"
    if netlist_export.is_file():
        document = json.loads(netlist_export.read_text(encoding="utf-8"))
        entries = {}
        for row in document.get("files", []):
            source = str(row.get("source", "")).replace("\\", "/")
            base = source.rsplit("/", 1)[-1]
            if base in {name for name, _, _ in common.PARAMETER_LAYOUT} and "/params/" in source:
                entries[base] = row.get("source_sha256")
        result["netlist_export_parameter_sources"] = entries
    report_hashes = {}
    for directory in sorted(hardware.glob("g*/results/implementation/reports/utilization_route_flat.rpt")):
        report_hashes[common.posix(directory.relative_to(hardware))] = common.sha256_file(directory)
    result["imported_route_report_hashes"] = report_hashes
    result["distinct_route_reports"] = len(set(report_hashes.values()))
    result["measured_cross_weight_set_comparison_available"] = False
    result["note"] = (
        "The development workspace contains one OOC core synthesis result and one routed board build. "
        "Several g*/ directories contain the same imported route reports (identical SHA-256) combined with "
        "different parameter directories, so they are parameter-binding variants of one build, not "
        "independent builds per weight set. No measured resource/timing comparison between two weight sets "
        "exists; producing one requires a new synthesis run."
    )
    return result


def validation_measurements(repo: Path) -> dict:
    """Extract the recorded OOC synthesis result for the shipped v6 parameter set."""
    path = repo / "4_fpga" / "VALIDATION.md"
    if not path.is_file():
        return {"available": False}
    text = path.read_text(encoding="utf-8")
    result = {"available": True, "path": common.posix(path.relative_to(repo)),
              "sha256": common.sha256_file(path)}
    match = re.search(r'\{"architecture":"channel_first_spatial2_grouped".*?\}', text)
    if match:
        result["ooc_synthesis_build_result"] = json.loads(match.group(0))
    match = re.search(r"elapsed\s*≈\s*(\d+)\s*min", text)
    if match:
        result["ooc_synthesis_elapsed_min"] = int(match.group(1))
    result["routed_build_status"] = "NOT RUN in the packaged environment (no routed DCP or bitstream shipped)"
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out-dir", default=str(common.campaign_paths.ARCH_OUT),
                        help="default: <repo>/work/arch_independence")
    parser.add_argument("--repo-root", default="")
    parser.add_argument("--rtl-root", default="")
    parser.add_argument("--workspace-root", default="")
    parser.add_argument("--skip-manifest-check", action="store_true")
    common.campaign_paths.add_overwrite_option(parser)
    args = parser.parse_args(argv)
    common.campaign_paths.refuse_recorded(parser, args.overwrite_recorded, args.out_dir)

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    repo = Path(args.repo_root).resolve() if args.repo_root else common.default_repo_root()
    rtl_root = find_rtl_root(repo, args.rtl_root)
    workspace = (Path(args.workspace_root).resolve() if args.workspace_root
                 else common.WORKSPACE_ROOT)
    hardware_root = repo / "hardware/openwifi-hw-cf2r2/channel_first"

    roots = {"simulation_copy": inventory(rtl_root)}
    if (hardware_root / "rtl/cf_pkg.sv").is_file():
        roots["hardware_copy"] = inventory(hardware_root)
    cross_root = {}
    if len(roots) == 2:
        names = ("simulation_copy", "hardware_copy")
        cross_root = {
            "rtl_files_byte_identical": all(
                left["sha256"] == right["sha256"]
                for left, right in zip(roots[names[0]]["rtl_files"], roots[names[1]]["rtl_files"])),
            "ip_xci_byte_identical": roots[names[0]]["ip_xci_sha256"] == roots[names[1]]["ip_xci_sha256"],
            "rtl_file_count": roots[names[0]]["rtl_file_count"],
            "ip_xci_count": roots[names[0]]["ip_xci_count"],
        }

    defines = parse_defines(rtl_root / "rtl/arithmetic/ce_core_rtl_defs.vh")
    rom_depth_map = {
        "bnn_weights.mem": ("CE_ROM_W", defines.get("CE_ROM_W")),
        "bnn_rsign.mem": ("CE_ROM_RS", defines.get("CE_ROM_RS")),
        "bnn_rprelu.mem": ("CE_ROM_ACT", defines.get("CE_ROM_ACT")),
        "bnn_affine.mem": ("CE_ROM_AFF", defines.get("CE_ROM_AFF")),
        "bnn_fp_layers.mem": ("CE_ROM_FP", defines.get("CE_ROM_FP")),
        "bnn_snr.mem": ("CE_ROM_SNR", defines.get("CE_ROM_SNR")),
    }
    width_rules = {
        "bnn_weights.mem": "64",  # logic [63:0] w_rom, one 64-channel sign bitmap per tap
        "bnn_rsign.mem": "CE_PW_ACT",
        "bnn_rprelu.mem": "2*CE_PW_ACT + CE_PW_SLOPE",
        "bnn_affine.mem": "CE_PW_SCALE + CE_PW_ACT",
        "bnn_fp_layers.mem": "CE_PW_FP",
        "bnn_snr.mem": "CE_PW_SNR",
    }

    def eval_with_defines(expression):
        names = set(re.findall(r"[A-Za-z_]\w*", expression))
        if any(name not in defines for name in names):
            return None
        return int(eval(expression, {"__builtins__": {}}, {name: defines[name] for name in names}))  # noqa: S307

    declared = []
    for name, depth, width in common.PARAMETER_LAYOUT:
        macro, declared_depth = rom_depth_map[name]
        width_expression = width_rules[name]
        declared_width = eval_with_defines(width_expression)
        declared.append({"mem_file": name, "layout_words": depth, "layout_width_bits": width,
                         "rtl_depth_macro": macro, "rtl_declared_words": declared_depth,
                         "depth_matches": declared_depth == depth,
                         "rtl_width_expression": width_expression,
                         "rtl_declared_width_bits": declared_width,
                         "width_matches_layout": declared_width == width})
    sites = readmemh_sites(rtl_root)
    active_grouped_sites = [site for site in sites if Path(site["file"]).name != "cf_block.sv"]
    unused_alternative_sites = [site for site in sites if Path(site["file"]).name == "cf_block.sv"]
    site_mems = sorted({site["mem_file"] for site in active_grouped_sites})
    # Cross-check the declared ROM element width against the exported word width.
    array_for_mem = {"bnn_weights.mem": "w_rom", "bnn_rsign.mem": "rs_rom",
                     "bnn_rprelu.mem": "act_rom", "bnn_affine.mem": "aff_rom",
                     "bnn_fp_layers.mem": "fp_rom"}
    early_declarations = rom_declarations(rtl_root)
    for row in declared:
        array = array_for_mem.get(row["mem_file"])
        candidates = [item for item in early_declarations if item["array"] == array]
        chosen = next((item for item in candidates if not item["file"].endswith("cf_block.sv")),
                      candidates[0] if candidates else None)
        row["rtl_rom_array"] = array
        row["rtl_declared_element_bits"] = chosen["element_bits"] if chosen else None
        row["rtl_declared_in_file"] = chosen["file"] if chosen else None
        row["width_matches_layout"] = bool(
            row["width_matches_layout"]
            and (chosen is None or chosen["element_bits"] == row["layout_width_bits"])
        )
    declarations = rom_declarations(rtl_root)
    declarations_by_array = {row["array"]: row for row in declarations}
    for site in sites:
        declaration = declarations_by_array.get(site["target_array"])
        site["declared_element_bits"] = declaration["element_bits"] if declaration else None
        site["declared_depth_expression"] = declaration["depth_expression"] if declaration else None

    citations = []
    for rel, needle, purpose in CITATIONS:
        path = rtl_root / rel
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        for index, line in enumerate(text.splitlines(), start=1):
            if needle in line:
                citations.append({"file": rel, "line": index, "purpose": purpose,
                                  "text": line.strip()[:200]})
                break

    audit = {
        "schema_version": common.SCHEMA_VERSION,
        "analysis": "architecture_independence_rtl_weight_path_audit",
        "generated_utc": common.utc_now(),
        "environment": common.environment(),
        "rtl_root": common.posix(rtl_root),
        "rtl_roots": roots,
        "cross_root_identity": cross_root,
        "frozen_repository_manifest": ({"available": False} if args.skip_manifest_check
                                       else frozen_manifest_check(repo)),
        "parameter_rom_layout": {
            "declared_memories": declared,
            "readmemh_sites": sites,
            "readmemh_site_count": len(sites),
            "active_grouped_core_readmemh_sites": active_grouped_sites,
            "active_grouped_core_readmemh_site_count": len(active_grouped_sites),
            "unused_alternative_readmemh_sites": unused_alternative_sites,
            "unused_alternative_note": "cf_block.sv is the unused paired-baseline alternative; "
                                       "cf2_shared_config.py excludes it from the grouped core closure",
            "mem_files_referenced": site_mems,
            "six_mem_files_referenced": site_mems == sorted(name for name, _, _ in common.PARAMETER_LAYOUT),
            "all_depths_match_layout": all(row["depth_matches"] for row in declared),
            "all_widths_match_layout": all(row["width_matches_layout"] for row in declared),
            "architecture_constants": {
                key: defines.get(key) for key in
                ("CE_NL", "CE_CH", "CE_NFFT", "CE_K", "CE_KIO", "CE_GROUPS", "CE_CPG",
                 "CE_PW_ACT", "CE_PF_ACT", "CE_PW_SLOPE", "CE_PF_SLOPE", "CE_PW_SCALE", "CE_PF_SCALE",
                 "CE_PW_W", "CE_PF_W", "CE_PW_FP", "CE_FX_ACT", "CE_FW_ACT", "CE_FW_X", "CE_FW_BNO",
                 "CE_FW_HEAD", "CE_SNR_NL", "CE_SNR_NE") if defines.get(key) is not None
            },

            "rom_declarations": declarations,
            "parameter_dir_override": {
                "macro": "CE_PARAM_DIR",
                "defaults": re.findall(r"define\s+CE_PARAM_DIR\s+\"([^\"]+)\"",
                                       (rtl_root / "rtl/arithmetic/ce_core_rtl_defs.vh").read_text(encoding="utf-8")),
                "note": "both build flows rewrite this macro to the private captured params directory; "
                        "the RTL logic is unchanged by the rewrite",
            },
        },
        "runtime_weight_path": runtime_load_path(rtl_root, repo),
        "weight_consumption": weight_consumption(rtl_root),
        "control_independence": control_independence(rtl_root),
        "build_flow": build_flow_evidence(hardware_root if hardware_root.is_dir() else rtl_root),
        "citations": citations,
        "what_changes_with_new_weights": {
            "changes": [
                "the six fixed-point parameter MEM files (bnn_weights, bnn_rsign, bnn_rprelu, bnn_affine, bnn_fp_layers, bnn_snr)",
                "the derived software artifacts: the floating C++ header, ce_core_params_fx.h and bnn_params.json",
                "SHA-256 bindings and build products that embed the MEM constants: source_manifest.json, "
                "synthesized.dcp, routed.dcp and the generated bitstream",
            ],
            "does_not_change": [
                "14 active RTL source files (byte-identical simulation/hardware/workspace copies)",
                "18 Block Memory Generator XCI configurations for the activation maps",
                "parameter word counts, word widths, address maps and fixed-point formats",
                "the module ports, FSM structure, pipeline depth, PE count, engine ownership and bank profile",
                "build.tcl / capture_build_sources.py / board binding scripts, the generated timing.xdc "
                "(period and clock site are command-line options) and the board XDC pin constraints",
            ],
        },
        "bitstream_consequences": {
            "weights_are_elaboration_time_constants": True,
            "runtime_reconfiguration_supported": False,
            "rtl_redesign_required": False,
            "rebuild_required": True,
            "reason": (
                "The six MEM files are read by $readmemh in initial blocks. Vivado resolves those contents "
                "during elaboration/synthesis and bakes them into the netlist (and therefore the bitstream). "
                "There is no AXI/register/DMA write path to any parameter array, so the weights cannot be "
                "changed after configuration. Adapting to new weight values therefore means re-running "
                "synthesis/implementation with the new MEM contents: a new bitstream, not an RTL change."
            ),
            "provable_structural_invariants": [
                "same number and depth/width of parameter memories (6 files, 7576 words)",
                "same ROM address map and fixed-point formats (checked by the exporter and the RTL defines)",
                "same 1080 RAMB18-equivalent activation-map BRAM count: build.tcl asserts the default "
                "profile map inventory equals 64/4 banks and exactly 1080 RAM18 equivalents",
                "same arithmetic operator widths and pipeline stages: no data-dependent control flow",
                "same DSP inference conditions: multipliers are fixed-width operators whose operand values "
                "do not affect inference",
            ],
            "not_proven": [
                "bit-identical LUT/FF counts: synthesis constant propagation of the ROM contents can change "
                "LUT packing and carry-chain optimisation",
                "bit-identical post-route timing: placement/routing of constant-driven logic can shift WNS/WHS",
                "bit-identical bitstream",
            ],
            "upstream_stated_caveat": (
                "hardware/openwifi-hw-cf2r2/channel_first/README.md: 'Hardware cost is checkpoint-invariant "
                "only up to synthesis constant propagation: the two checkpoints have the same word formats "
                "and ROM sizes, so LUT/FF/DSP/BRAM counts are expected to be identical or nearly identical, "
                "but no cycle-accurate or post-synthesis equivalence is claimed for the other checkpoint.'"
            ),
        },
        "existing_measurements": {
            "packaged_release": validation_measurements(repo),
            "development_workspace": workspace_evidence(workspace, repo),
            "summary": (
                "One OOC synthesis (v6 parameters) and one routed board build exist with recorded resource "
                "and timing numbers. No independent build with a second weight set exists in either tree, so "
                "cross-weight-set resource/timing equality is NOT established by existing evidence."
            ),
        },
        "optional_next_steps": list(OPTIONAL_NEXT_STEPS),
        "scope": (
            "Static RTL/artifact audit and existing-evidence review. No synthesis, implementation, "
            "bitstream generation or RTL simulation was run for this analysis."
        ),
    }
    json_path = common.write_json(out_dir / "rtl_weight_path_audit.json", audit)

    rows = []
    for row in declared:
        rows.append({"section": "parameter_memory", "artifact": row["mem_file"], "item": row["rtl_depth_macro"],
                     "kind": "layout", "count": row["layout_words"], "equal": row["depth_matches"],
                     "detail": f"width={row['layout_width_bits']} bits declared={row['rtl_declared_words']} words"})
    for site in sites:
        rows.append({"section": "readmemh", "artifact": site["mem_file"], "item": f"{site['file']}:{site['line']}",
                     "kind": "elaboration_time_load", "count": 1, "equal": True,
                     "detail": f"target={site['target_array']} initial={site['inside_initial_block']}"})
    for row in citations:
        rows.append({"section": "citation", "artifact": row["file"], "item": f"line {row['line']}",
                     "kind": row["purpose"], "count": 1, "equal": True, "detail": row["text"]})
    rows.append({"section": "runtime_weight_path", "artifact": "rtl", "item": "runtime_weight_load_path",
                 "kind": "interface", "count": 0,
                 "equal": not audit["runtime_weight_path"]["runtime_weight_load_path_exists"],
                 "detail": "no AXI/register/DMA path to the parameter ROMs"})
    rows.append({"section": "control_independence", "artifact": "rtl", "item": "data_dependent_control_conditions",
                 "kind": "count", "count": audit["control_independence"]["data_dependent_control_condition_count"],
                 "equal": audit["control_independence"]["data_dependent_control_condition_count"] == 0,
                 "detail": f"{audit['control_independence']['condition_count_total']} conditions scanned"})
    for label, build in audit["existing_measurements"]["development_workspace"].get("existing_builds", {}).items():
        result = build["result"]
        rows.append({"section": "existing_build", "artifact": label, "item": "resource/timing",
                     "kind": build["path"], "count": 1, "equal": True,
                     "detail": json.dumps({key: result.get(key) for key in
                                           ("setup_slack_ns", "hold_slack_ns", "RAMB18E2", "DSP48E2",
                                            "LUT_primitives", "FF_primitives", "status")})})
    csv_path = common.write_csv(out_dir / "rtl_weight_path_audit.csv",
                                ["section", "artifact", "item", "kind", "count", "equal", "detail"], rows)

    print("rtl_weight_path_audit")
    print(f"  RTL root: {common.posix(rtl_root)}")
    print(f"  active RTL files: {roots['simulation_copy']['rtl_file_count']}  "
          f"sim==hardware copies: {cross_root.get('rtl_files_byte_identical')}")
    print(f"  $readmemh sites: {len(sites)}  mem files referenced: {site_mems}")
    print(f"  ROM depths match exporter layout: {all(row['depth_matches'] for row in declared)}")
    print(f"  runtime weight-load path: {audit['runtime_weight_path']['runtime_weight_load_path_exists']}")
    print(f"  data-dependent control conditions: "
          f"{audit['control_independence']['data_dependent_control_condition_count']} "
          f"of {audit['control_independence']['condition_count_total']}")
    print(f"  weights are synthesis-time ROM constants -> rebuild required: "
          f"{audit['bitstream_consequences']['rebuild_required']} (no RTL redesign)")
    print(f"  existing measured builds: "
          f"{list(audit['existing_measurements']['development_workspace'].get('existing_builds', {}))}")
    print(f"  wrote {common.posix(json_path)}")
    print(f"  wrote {common.posix(csv_path)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
