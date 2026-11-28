"""Isolated full openofdm_rx backend with original CE or floating C++ CE.

The existing cesim receiver and functional Viterbi simulation model are reused.
Only copied testbench/configuration files are adapted. A worker owns one backend
directory; cases in that worker run sequentially against one compiled snapshot.
Each case preserves its own inputs, logs and retained receiver dumps. This module
does not define packet error statistics or replace the receiver with a new model.
"""
from __future__ import annotations

import argparse
import contextlib
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
# Repository adaptation (the research workspace used the full 327 MiB tree "openwifi-hw-cesim" and the
# Vivado-generated simulation scripts below ip/openofdm_rx/openofdm_rx/*.sim/): the trimmed subset that this
# backend actually opens lives in cesim_min/ (see cesim_min/README.md); the compile lists are in sim_template/.
TREE = ROOT / "cesim_min"
RTL = TREE / "ip/openofdm_rx/verilog"
TEMPLATE = TREE / "sim_template"
# The AMD Viterbi functional-simulation netlist is never shipped (licence); generate it with
# cesim_min/tools/prepare_cesim_min.py or point RGBRN_VITERBI_FUNCSIM at an existing file.
VITERBI_FUNCSIM = Path(os.environ.get("RGBRN_VITERBI_FUNCSIM") or (TREE / "viterbi_v7_0_funcsim.v"))
DEFAULT_WEIGHTS = TREE / "ce_dpi/ce_core_weights_s16mr_pc.h"


def _repo_root_module():
    """tools/repo_root.py (the Vivado lookup shared by the repository), or None for a copy of this folder elsewhere."""
    for parent in Path(__file__).resolve().parents:
        if (parent / "tools" / "repo_root.py").is_file():
            if str(parent / "tools") not in sys.path:
                sys.path.append(str(parent / "tools"))
            import repo_root
            return repo_root
    return None


def _install_dir(value):
    """The install directory for a value that names it, vivado / vivado.bat or the bin folder; else the value."""
    rr = _repo_root_module()
    found = rr.vivado_install_dir(value) if rr else None
    if found:
        return found
    path = Path(value)
    return path.parent if path.name.lower() == "bin" else path


def _default_vivado():
    """Vivado install directory (the one that holds settings64.bat) from VIVADO / CF_VIVADO / HWAXI_VIVADO, else of
    the vivado on PATH (tools/repo_root.py).  When none resolves, the first variable that is set is returned, so that
    the error names it."""
    rr = _repo_root_module()
    if rr:
        try:
            return rr.vivado_root()
        except rr.ToolNotFound:
            pass
    for name in ("VIVADO", "CF_VIVADO", "HWAXI_VIVADO"):
        value = os.environ.get(name, "").strip().strip('"')
        if value:
            return _install_dir(value)
    return Path("VIVADO-not-set")


DEFAULT_VIVADO = _default_vivado()
SNAPSHOT = "system_error_rate_behav"
KEEP = ("demod_out.txt", "byte_out.txt", "descramble_out.txt", "fcs_out.txt",
        "signal_out.txt", "ht_sig_out.txt", "phy_len.txt", "status_code.txt",
        "short_preamble_detected.txt", "sync_long_frame_detected.txt",
        "ce_y_in.txt", "ce_shadow_h.txt", "ce_probe.txt", "receiver_events.tsv",
        "data_byte_out.txt", "packet_header_out.txt", "data_demod_out.txt")
CPP_ONLY_DUMPS = ("ce_y_in.txt", "ce_shadow_h.txt", "ce_probe.txt")
BAD_LOG = re.compile(r"(?im)^\s*(?:ERROR:|FATAL:|Fatal:|Error:|Failure:)")
# The research workspace rebased absolute paths of an older project location onto ROOT; the shipped
# tree contains no such paths, so this expression only documents the hook and never matches.
OLD_ROOT = re.compile(r"(?i)@LEGACY_PROJECT_ROOT@")


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _json(path, value):
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _rebase(value):
    return OLD_ROOT.sub(lambda match: ROOT.as_posix(), value)


def _quoted(value):
    value = str(value)
    if any(char in value for char in '\r\n"%'):
        raise ValueError(f"Unsupported Windows batch argument: {value!r}")
    return '"' + value + '"'


def _tool_args(path, name):
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        if re.match(r"(?i)^\s*call\s+" + name + r"\s", line):
            args = shlex.split(line.strip(), posix=False)[2:]
            return [_rebase(v[1:-1] if v.startswith('"') and v.endswith('"') else v)
                    for v in args if v != "--incr"]
    raise ValueError(f"Missing {name} command in {path}")


@contextlib.contextmanager
def _lock(directory):
    """Never implicitly remove a lock: separate workers need separate backends."""
    path = Path(directory) / "backend.lock"
    with path.open("x", encoding="ascii") as stream:
        stream.write(str(os.getpid()))
    try:
        yield
    finally:
        path.unlink(missing_ok=True)


def _execute(run_dir, cwd, log_dir, name, tool, args, timeout_seconds):
    manifest = json.loads((Path(run_dir) / "backend.json").read_text(encoding="utf-8"))
    vivado = Path(manifest["vivado"])
    executable = vivado / "bin" / (tool + ".bat")
    if not executable.is_file():
        raise FileNotFoundError(executable)
    command = " ".join(_quoted(v) for v in [executable, *args])
    log_dir = Path(log_dir)
    wrapper = log_dir / (name + ".bat")
    wrapper.write_bytes(("\r\n".join([
        "@echo off", "set NoDefaultCurrentDirectoryInExePath=", "set PYTHONHOME=", "set PYTHONPATH=",
        "set PYTHONDONTWRITEBYTECODE=1", "call " + _quoted(vivado / "settings64.bat") + " >nul",
        "set PYTHONHOME=", "set PYTHONPATH=", "call " + command, "exit /b %errorlevel%", ""
    ])).encode("ascii"))
    report = {"started_at": _now(), "cwd": str(cwd), "command": command,
              "log": str(log_dir / (name + ".console.log")), "timeout_seconds": timeout_seconds}
    _json(log_dir / (name + ".command.json"), report)
    started = time.perf_counter()
    with Path(report["log"]).open("wb") as stream:
        process = subprocess.Popen(["cmd.exe", "/d", "/c", str(wrapper)], cwd=cwd,
                                   stdout=stream, stderr=subprocess.STDOUT,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        report["pid"] = process.pid
        _json(log_dir / (name + ".command.json"), report)
        try:
            report["exit_code"] = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            # Kill only the process tree created by this command, not other workers.
            subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            process.wait(timeout=30)
            report.update(exit_code=process.returncode, timed_out=True)
    report.update(wall_seconds=time.perf_counter() - started, finished_at=_now())
    _json(log_dir / (name + ".command.json"), report)
    content = Path(report["log"]).read_text(encoding="utf-8", errors="replace")
    if report.get("timed_out") or report["exit_code"] != 0 or BAD_LOG.search(content):
        raise RuntimeError(f"{name} failed; evidence preserved in {report['log']}")
    return report


def _runtime_mode(source):
    anchor = "    initial begin\n        if (LAT < 130)"
    if source.count(anchor) != 1:
        raise ValueError("Unrecognized CE wrapper initial block")
    source = source.replace(anchor, '''    integer experiment_mode;
    initial begin
        experiment_mode = MODE;
        if ($value$plusargs("CE_MODE=%d", experiment_mode)) begin end
        if (experiment_mode != 0 && experiment_mode != 1 && experiment_mode != 3)
            $fatal(1, "Unsupported CE_MODE %0d", experiment_mode);
        $display("SYSTEM_CE_MODE %0d", experiment_mode);
        if (LAT < 130)''')
    if source.count("g_o, MODE);") != 1 or source.count("rc, MODE);") != 1:
        raise ValueError("Unrecognized CE DPI mode call")
    return source.replace("g_o, MODE);", "g_o, experiment_mode);").replace("rc, MODE);", "rc, experiment_mode);")


def _instrument_tb(source, estimator="cpp"):
    """Remove diagnostic writes only; receiver stimulus and logic remain intact."""
    keep = set(KEEP) | {"sample_file_name.txt"}
    handles = {}
    pattern = re.compile(r'(\w+)\s*=\s*\$fopen\("(?:\./)?([^"\n]+)",\s*"w"\);')
    for match in pattern.finditer(source):
        handles[match[1]] = match[2]
    disabled = {handle for handle, name in handles.items() if name not in keep}
    source = pattern.sub(lambda match: match[0] if match[1] not in disabled else match[1] + " = 0;", source)
    # Statements may span lines. A semicolon preserves any enclosing if body.
    task = re.compile(r'\$(fwrite|fdisplay|fflush|fclose)\(\s*(\w+)\b.*?\);', re.S)
    source = task.sub(lambda match: ";" if match[2] in disabled or match[1] == "fflush" else match[0], source)
    if source.count("        $finish;") != 1:
        raise ValueError("Expected exactly one testbench completion point")
    source = source.replace("        $finish;", '''        $display("SYSTEM_CASE_COMPLETE iq_count=%0d time_ps=%0t fcs_records=%0d fcs_ok=%0d", iq_count, $time, backend_fcs_records, backend_fcs_ok);
        $fclose(backend_events_fd);
        $fclose(backend_byte_fd);
        $fclose(backend_header_fd);
        $fclose(backend_demod_fd);
        $finish;''')
    for old, new in (
        (".rstn(~reset)", ".rstn(~(reset | backend_trial_reset))"),
        (".reset(reset | receiver_rst)", ".reset(reset | receiver_rst | backend_trial_reset)"),
        (".reset_without_watchdog(reset)", ".reset_without_watchdog(reset | backend_trial_reset)"),
    ):
        if source.count(old) != 1:
            raise ValueError("Unrecognized receiver reset boundary: " + old)
        source = source.replace(old, new)
    if source.count("endmodule") != 1:
        raise ValueError("Expected one dot11_tb module")
    declarations = '''
// Experiment-only trial reset/logging state. Declare before receiver port use.
integer backend_events_fd, backend_fcs_records = 0, backend_fcs_ok = 0;
integer backend_byte_fd, backend_header_fd, backend_demod_fd;
integer backend_previous_state = -1;
integer backend_packet_stride = 0;
wire backend_trial_reset;
'''
    if source.count("module dot11_tb;") != 1:
        raise ValueError("Unrecognized testbench module declaration")
    source = source.replace("module dot11_tb;", "module dot11_tb;\n" + declarations)
    monitor = '''
// Receiver-only trial reset; TB file index/sample count remain continuous.
assign backend_trial_reset = backend_packet_stride > 0 ? ((iq_count % backend_packet_stride) < 20) : 1'b0;
initial begin
    if ($value$plusargs("SYS_PACKET_STRIDE=%d", backend_packet_stride)) begin end
    if (backend_packet_stride != 0 && backend_packet_stride < 120)
        $fatal(1, "SYS_PACKET_STRIDE must be zero or at least 120 samples");
    $display("SYSTEM_PACKET_STRIDE %0d RESET_SAMPLES 20", backend_packet_stride);
    backend_events_fd = $fopen("receiver_events.tsv", "w");
    backend_byte_fd = $fopen("data_byte_out.txt", "w");
    backend_header_fd = $fopen("packet_header_out.txt", "w");
    backend_demod_fd = $fopen("data_demod_out.txt", "w");
    $fwrite(backend_events_fd, "# event iq_count time_ps state value_hex\\n");
end
always @(posedge clock) begin
    if ($time < 200) $display("SYSTEM_STARTUP time_ps=%0t reset=%b trial_reset=%b rx_reset=%b state=%0d", $time, reset, backend_trial_reset, receiver_rst, state);
    if (!reset && !backend_trial_reset && enable) begin
        if (state != backend_previous_state) begin
            $fwrite(backend_events_fd, "STATE %0d %0t %0d 0\\n", iq_count, $time, state);
            backend_previous_state = state;
        end
        if (dot11_inst.byte_out_strobe && dot11_inst.ofdm_decoder_inst.reset == 0)
            $fwrite(backend_events_fd, "BYTE %0d %0t %0d %02x\\n", iq_count, $time, state, dot11_inst.byte_out);
        if (state == S_DECODE_DATA && dot11_inst.byte_out_strobe && dot11_inst.ofdm_decoder_inst.reset == 0)
            $fwrite(backend_byte_fd, "%0d %0d %02x\\n", iq_count, dot11_inst.byte_count, dot11_inst.byte_out);
        if (state == S_DECODE_DATA && dot11_inst.ofdm_decoder_inst.demod_out_strobe && dot11_inst.demod_is_ongoing && dot11_inst.ofdm_decoder_inst.reset == 0)
            $fwrite(backend_demod_fd, "%0d %b %b %b %b %b %b\\n", iq_count, dot11_inst.ofdm_decoder_inst.demod_out[0], dot11_inst.ofdm_decoder_inst.demod_out[1], dot11_inst.ofdm_decoder_inst.demod_out[2], dot11_inst.ofdm_decoder_inst.demod_out[3], dot11_inst.ofdm_decoder_inst.demod_out[4], dot11_inst.ofdm_decoder_inst.demod_out[5]);
        if (dot11_inst.fcs_out_strobe) begin
            backend_fcs_records = backend_fcs_records + 1;
            if (dot11_inst.fcs_ok) backend_fcs_ok = backend_fcs_ok + 1;
            $fwrite(backend_events_fd, "FCS %0d %0t %0d %01x\\n", iq_count, $time, state, dot11_inst.fcs_ok);
        end
        if (pkt_header_valid_strobe) begin
            $fwrite(backend_events_fd, "HEADER %0d %0t %0d %01x\\n", iq_count, $time, state, pkt_header_valid);
            $fwrite(backend_header_fd, "%0d %0d %0d %0d %0d %0d\\n", iq_count, pkt_header_valid, dot11_inst.pkt_len, (dot11_inst.pkt_rate & 127), dot11_inst.pkt_ht, dot11_inst.pkt_rate);
        end
    end
end
'''
    if estimator not in ("cpp", "original_openwifi"):
        raise ValueError("Unknown channel estimator")
    original = estimator == "original_openwifi"
    marker = f'SYSTEM_ESTIMATOR {estimator} CE_EN={0 if original else 1} HT_KEEP={0 if original else 1}'
    monitor += '\ninitial $display("' + marker + '");\n'
    if original:
        # These paths exist in both branches; no g_nn hierarchy is elaborated.
        monitor += '''
initial begin
    if (dot11_inst.equalizer_inst.chan_est_inst.CE_EN != 0 ||
        dot11_inst.equalizer_inst.chan_est_inst.HT_KEEP != 0)
        $fatal(1, "Original CE configuration must bypass C++ and clear HT_KEEP");
end
always @(posedge clock) begin
    if (!reset && !backend_trial_reset && enable &&
        dot11_inst.equalizer_inst.chan_est_inst.u_orig.lts_in_stb &&
        dot11_inst.equalizer_inst.chan_est_inst.u_orig.lts_waddr == 63) begin
        if (dot11_inst.equalizer_inst.state == 1)
            $display("SYSTEM_ORIGINAL_LEGACY_LTF_COMPLETE iq_count=%0d", iq_count);
        if (dot11_inst.equalizer_inst.state == 6)
            $display("SYSTEM_ORIGINAL_HT_LTF_COMPLETE iq_count=%0d", iq_count);
    end
end
'''
    return source.replace("endmodule", monitor + "\nendmodule"), sorted(handles[h] for h in disabled)


def prepare_backend(run_dir, *, weights_header=None, vivado=DEFAULT_VIVADO, estimator="cpp"):
    if estimator not in ("cpp", "original_openwifi"):
        raise ValueError("estimator must be 'cpp' or 'original_openwifi'")
    original = estimator == "original_openwifi"
    out = Path(run_dir).resolve()
    if out.exists():
        raise FileExistsError(f"Backend must be a new directory: {out}")
    _quoted(out).encode("ascii")
    vivado = Path(vivado).resolve()
    if not (vivado / "settings64.bat").is_file():
        vivado = Path(_install_dir(str(vivado))).resolve()      # --vivado may name vivado.bat or the bin folder
    if not (vivado / "settings64.bat").is_file():
        raise FileNotFoundError(vivado / "settings64.bat")
    weights = Path(weights_header or DEFAULT_WEIGHTS).resolve()
    if not weights.is_file():
        raise FileNotFoundError(weights)
    binding = None
    binding_path = weights.with_suffix(".manifest.json")
    if binding_path.is_file():
        sys.path.insert(0, str(ROOT))
        from paper_experiments.export_cpp import verify_export
        metadata = json.loads(binding_path.read_text(encoding="utf-8"))
        binding = verify_export(weights, metadata["checkpoint"])
    out.mkdir(parents=True)
    src, work = out / "source", out / "work"
    private_rtl, dpi = src / "verilog", src / "ce_dpi"
    private_rtl.mkdir(parents=True)
    dpi.mkdir()
    work.mkdir()
    copies, source_rows = {}, []
    def copy(path, dest):
        path, dest = Path(path).resolve(), Path(dest).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, dest)
        if path.suffix.lower() in {".v", ".sv", ".vh", ".svh", ".h", ".cpp", ".txt", ".mif", ".mem"}:
            content = dest.read_text(encoding="utf-8-sig")
            relocated = _rebase(content)
            if relocated != content:
                dest.write_text(relocated, encoding="utf-8")
        copies[path] = dest
        source_rows.append({"source": str(path), "snapshot": str(dest), "source_sha256": sha(path)})
    for path in RTL.iterdir():
        if path.is_file():
            copy(path, private_rtl / path.name)
    copies[RTL.resolve()] = private_rtl
    for name in ("ce_core.h", "ce_core_model.cpp", "ce_core_dpi.cpp"):
        copy(TREE / "ce_dpi" / name, dpi / name)
    copy(weights, dpi / "ce_core_weights_s16mr_pc.h")
    definitions = '''`ifndef COSIM_DEFS_V
`define COSIM_DEFS_V
`define CE_LAT_VAL 130
`define CE_EN_VAL 1
`define CE_MODE_VAL 1
`define CE_HT_KEEP_VAL 1
`define CE_NN_ON
`define CE_DATA_DIR "''' + private_rtl.as_posix() + '''/"
`endif
'''
    if original:
        definitions = definitions.replace("`define CE_EN_VAL 1", "`define CE_EN_VAL 0").replace(
            "`define CE_HT_KEEP_VAL 1", "`define CE_HT_KEEP_VAL 0").replace("`define CE_NN_ON\n", "")
    (private_rtl / "cosim_defs.v").write_text(definitions, encoding="ascii")
    predef = private_rtl / "openofdm_rx_pre_def.v"
    text, count = re.subn(r'(?m)^`define SAMPLE_FILE .+$', '`define SAMPLE_FILE "board_stim.txt"', predef.read_text())
    if count != 1:
        raise ValueError("Expected one SAMPLE_FILE macro")
    predef.write_text(text, encoding="utf-8")
    wrapper = private_rtl / "ce_core_dpi.sv"
    if not original:
        wrapper.write_text(_runtime_mode(wrapper.read_text(encoding="utf-8-sig")), encoding="utf-8")
    tb = private_rtl / "dot11_tb.v"
    text, removed = _instrument_tb(tb.read_text(encoding="utf-8-sig"), estimator)
    tb.write_text(text, encoding="utf-8")
    dependencies = []
    def absolute(match):
        raw = _rebase(match[1]).replace("@VIVADO@", vivado.as_posix()).replace(
            "@VITERBI_FUNCSIM@", VITERBI_FUNCSIM.as_posix())
        original = (Path(raw) if Path(raw).is_absolute() else TEMPLATE / raw).resolve()
        if not original.exists():
            raise FileNotFoundError(original)
        mapped = copies.get(original, original)
        if original.is_file() and mapped == original and not str(original).lower().startswith(str(vivado).lower()):
            try:
                relative = original.relative_to(TREE)
            except ValueError:
                relative = Path("external") / original.name
            mapped = src / "generated" / relative
            if not mapped.exists():
                copy(original, mapped)
        dependencies.append({"source": str(original), "used": str(mapped), "is_file": original.is_file(),
                             "sha256": sha(mapped) if mapped.is_file() else None})
        return '"' + mapped.as_posix() + '"'
    for suffix in ("vlog", "vhdl"):
        path = TEMPLATE / f"dot11_tb_{suffix}.prj"
        (work / path.name).write_text(re.sub(r'"([^"\r\n]+)"', absolute, path.read_text(encoding="utf-8-sig")), encoding="utf-8")
    # xsim.ini is the stock library map of the Vivado installation (identical to the workspace copy).
    stock_ini = TEMPLATE / "xsim.ini" if (TEMPLATE / "xsim.ini").is_file() else vivado / "data/xsim/xsim.ini"
    (work / "xsim.ini").write_text(_rebase(stock_ini.read_text()), encoding="utf-8")
    for pattern in ("*.mif", "*.mem"):
        for path in TEMPLATE.glob(pattern):
            copy(path, work / path.name)
    (work / "run_all.tcl").write_text("run all\nquit\n", encoding="ascii")
    compile_args = _tool_args(TEMPLATE / "compile.bat", "xvlog")
    vhdl_args = _tool_args(TEMPLATE / "compile.bat", "xvhdl")
    elaborate = _tool_args(TEMPLATE / "elaborate.bat", "xelab")
    elaborate[elaborate.index("-sv_root") + 1] = dpi.as_posix()
    elaborate[elaborate.index("--snapshot") + 1] = SNAPSHOT
    elaborate[elaborate.index("--debug") + 1] = "off"
    if original:
        for flag in ("-sv_lib", "-sv_root"):
            index = elaborate.index(flag)
            del elaborate[index:index + 2]
    for row in source_rows:
        row["snapshot_sha256"] = sha(row["snapshot"])
        row["private_adaptation"] = row["source_sha256"] != row["snapshot_sha256"]
    manifest = {"schema_version": 1, "status": "prepared", "created_at": _now(), "run_dir": str(out),
        "vivado": str(vivado), "work": str(work), "dpi": str(dpi), "snapshot": SNAPSHOT,
        "estimator": estimator, "weights_used": not original,
        "weights": {"source": str(weights), "source_sha256": sha(weights),
                    "compiled_snapshot": None if original else str(dpi / "ce_core_weights_s16mr_pc.h"),
                    "provenance_snapshot": str(dpi / "ce_core_weights_s16mr_pc.h"),
                    "used": not original, "checkpoint_binding": binding},
        "configuration": {"CE_EN": 0 if original else 1, "HT_KEEP": 0 if original else 1,
                          "CE_LAT_parameter": None if original else 130, "dpi_linked": not original,
                          "CE_arithmetic": "Original openwifi fixed-point channel estimator" if original else "C++ double with INT16 interfaces",
                          "CE_MODE_runtime_plusarg": [] if original else [0, 1, 3],
                          "force_ht_smoothing": 1, "disable_all_smoothing": 0,
                          "clock_hz": 100000000, "sample_rate_hz": 20000000,
                          "waveform_logging": False, "elaboration_debug": "off"},
        "commands": {"xvlog": compile_args, "xvhdl": vhdl_args, "xelab": elaborate},
        "removed_diagnostic_dumps": removed,
        "retained_dumps": [name for name in KEEP if not original or name not in CPP_ONLY_DUMPS],
        "required_dumps": [name for name in KEEP if not original or name not in CPP_ONLY_DUMPS],
        "not_applicable_dumps": {name: "not_applicable: original CE has no C++ shadow path" for name in CPP_ONLY_DUMPS} if original else {},
        "sources": source_rows, "dependencies": dependencies,
        "scope": ("Existing complete openofdm_rx functional simulation with original chan_est_orig bypass, including native HT-LTF re-estimation and testbench-enabled smoothing. No C++ CE is instantiated or linked. " if original else "Existing complete openofdm_rx functional simulation with floating C++ CE substitution. CE LAT is a behavioral schedule, not a measured accelerator latency. ") + "Viterbi uses the project's functional simulation model; this is not FPGA hardware evidence."}
    _json(out / "backend.json", manifest)
    return manifest


def _verify_snapshot(manifest):
    for row in manifest["sources"]:
        if sha(row["snapshot"]) != row["snapshot_sha256"]:
            raise RuntimeError(f"Backend source snapshot changed: {row['snapshot']}")


def compile_backend(run_dir, *, timeout_seconds=900):
    out = Path(run_dir).resolve()
    with _lock(out):
        path = out / "backend.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        _verify_snapshot(manifest)
        if manifest["status"] == "compiled":
            return manifest["compilation"]
        logs = out / "compile"
        attempt = 1
        while logs.exists():
            attempt += 1
            logs = out / f"compile_attempt_{attempt}"
        logs.mkdir(exist_ok=False)
        reports = []
        try:
            dpi, work = Path(manifest["dpi"]), Path(manifest["work"])
            original = manifest.get("estimator", "cpp") == "original_openwifi"
            if not original:
                reports.append(_execute(out, dpi, logs, "dpi_compile", "xsc", ["-c", "--gcc_compile_options", "-O2", "ce_core_model.cpp", "ce_core_dpi.cpp"], timeout_seconds))
                reports.append(_execute(out, dpi, logs, "dpi_link", "xsc", ["--shared", "-o", "dpi"], timeout_seconds))
                if not (dpi / "dpi.a").is_file():
                    raise RuntimeError("DPI library not produced")
            for name, tool in (("compile_verilog", "xvlog"), ("compile_vhdl", "xvhdl"), ("elaborate", "xelab")):
                reports.append(_execute(out, work, logs, name, tool, manifest["commands"][tool], timeout_seconds))
            if "Built simulation snapshot" not in (work / "elaborate.log").read_text(errors="replace"):
                raise RuntimeError("Elaborator did not confirm a built snapshot")
            manifest["compilation"] = {"status": "passed", "steps": reports,
                "attempt": attempt, "log_dir": str(logs),
                "wall_seconds": sum(r["wall_seconds"] for r in reports),
                "dpi_linked": not original, "dpi_sha256": None if original else sha(dpi / "dpi.a")}
            manifest["status"] = "compiled"
        except Exception as error:
            manifest["compilation"] = {"status": "failed", "error": str(error), "steps": reports,
                                       "attempt": attempt, "log_dir": str(logs)}
            _json(path, manifest)
            raise
        _json(path, manifest)
        return manifest["compilation"]


def run_case(run_dir, *, stimulus, case_name, mode, timeout_seconds=3600,
             packet_stride_samples=None):
    if mode not in (-1, 0, 1, 3) or not re.fullmatch(r"[A-Za-z0-9_-]+", case_name):
        raise ValueError("Require mode -1/0/1/3 and a safe case_name")
    stride = 0 if packet_stride_samples is None else packet_stride_samples
    if not isinstance(stride, int) or isinstance(stride, bool) or (stride != 0 and stride < 120):
        raise ValueError("packet_stride_samples must be None, zero, or an integer >=120")
    out, stimulus = Path(run_dir).resolve(), Path(stimulus).resolve()
    if not stimulus.is_file():
        raise FileNotFoundError(stimulus)
    with _lock(out):
        manifest = json.loads((out / "backend.json").read_text(encoding="utf-8"))
        if manifest["status"] != "compiled":
            raise RuntimeError("Compile backend before running cases")
        estimator = manifest.get("estimator", "cpp")
        original = estimator == "original_openwifi"
        if (mode == -1) != original:
            raise ValueError("mode -1 requires an original_openwifi snapshot; modes 0/1/3 require cpp")
        required_dumps = manifest.get("required_dumps", list(KEEP))
        _verify_snapshot(manifest)
        work = Path(manifest["work"])
        case = out / "cases" / case_name
        case.mkdir(parents=True, exist_ok=False)
        shutil.copyfile(stimulus, case / "stimulus.txt")
        shutil.copyfile(case / "stimulus.txt", work / "board_stim.txt")
        # Explicit per-worker output files only; previous cases are already saved.
        for name in KEEP:
            (work / name).unlink(missing_ok=True)
        report = {"status": "running", "case_name": case_name, "started_at": _now(),
            "mode": mode, "mode_name": {-1: "original_openwifi", 0: "ls", 1: "binary_cpp", 3: "ls_smooth"}[mode],
            "estimator": estimator, "weights_used": mode == 1,
            "required_dumps": required_dumps,
            "not_applicable_dumps": manifest.get("not_applicable_dumps", {}),
            "stimulus": str(stimulus), "stimulus_sha256": sha(stimulus),
            "weights": manifest["weights"], "configuration": manifest["configuration"],
            "isolated_packet_trials": bool(stride), "packet_stride_samples": stride or None,
            "trial_reset_samples": 20 if stride else 0,
            "trial_reset_scope": "receiver reset, receiver reset_without_watchdog, and external signal_watchdog; TB file index and sample count unchanged",
            "output_dir": str(case), "dumps": {}, "backend_manifest": str(out / "backend.json")}
        _json(case / "case.json", report)
        error = None
        try:
            plusargs = ["-testplusarg", f"SYS_PACKET_STRIDE={stride}"]
            if not original:
                plusargs += ["-testplusarg", f"CE_MODE={mode}"]
            execution = _execute(out, work, case, "simulate", "xsim",
                [SNAPSHOT, "-onfinish", "quit", "-tclbatch", "run_all.tcl", "-log", str(case / "simulate.log"),
                 *plusargs], timeout_seconds)
            report.update(execution=execution, wall_seconds=execution["wall_seconds"])
            log = Path(execution["log"]).read_text(errors="replace")
            mode_marker = "SYSTEM_ESTIMATOR original_openwifi CE_EN=0 HT_KEEP=0" if original else f"SYSTEM_CE_MODE {mode}"
            if mode_marker not in log or "SYSTEM_CASE_COMPLETE" not in log or f"SYSTEM_PACKET_STRIDE {stride} RESET_SAMPLES 20" not in log:
                raise RuntimeError("Missing runtime CE mode, packet isolation, or complete-input marker")
            if original:
                if "SYSTEM_CE_MODE" in log:
                    raise RuntimeError("Original CE unexpectedly instantiated the C++ wrapper")
                report["native_ce_events"] = {
                    "legacy_ltf_completions": log.count("SYSTEM_ORIGINAL_LEGACY_LTF_COMPLETE"),
                    "ht_ltf_completions": log.count("SYSTEM_ORIGINAL_HT_LTF_COMPLETE"),
                    "log": execution["log"],
                    "log_sha256": sha(execution["log"]),
                }
            report["completion"] = next(line.strip() for line in log.splitlines() if "SYSTEM_CASE_COMPLETE" in line)
            report["status"] = "completed"
        except Exception as exc:
            report.update(status="failed", error=str(exc))
            error = exc
        finally:
            for name in KEEP:
                path = work / name
                if path.is_file():
                    dest = case / name
                    shutil.copyfile(path, dest)
                    report["dumps"][name] = {"path": str(dest), "sha256": sha(dest), "bytes": dest.stat().st_size}
            report["waveform_files"] = [{"name": p.name, "bytes": p.stat().st_size} for p in work.glob("*.wdb")]
            report["finished_at"] = _now()
            if report["status"] == "completed" and set(required_dumps) - set(report["dumps"]):
                report.update(status="failed", error="Missing expected receiver dump files")
                error = RuntimeError(report["error"])
            if report["status"] == "completed" and original and set(CPP_ONLY_DUMPS) & set(report["dumps"]):
                report.update(status="failed", error="Original CE unexpectedly produced C++ shadow diagnostics")
                error = RuntimeError(report["error"])
            _json(case / "case.json", report)
        if error:
            raise error
        return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--weights-header")
    p.add_argument("--estimator", choices=("cpp", "original_openwifi"), default="cpp")
    p.add_argument("--vivado", default=str(DEFAULT_VIVADO))
    p = sub.add_parser("compile")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--timeout", type=float, default=900)
    p = sub.add_parser("run")
    p.add_argument("--run-dir", required=True)
    p.add_argument("--stimulus", required=True)
    p.add_argument("--case-name", required=True)
    p.add_argument("--mode", type=int, choices=(-1, 0, 1, 3), required=True)
    p.add_argument("--packet-stride-samples", type=int)
    p.add_argument("--timeout", type=float, default=3600)
    args = parser.parse_args(argv)
    if args.action == "prepare":
        result = prepare_backend(args.run_dir, weights_header=args.weights_header, vivado=args.vivado,
                                 estimator=args.estimator)
    elif args.action == "compile":
        result = compile_backend(args.run_dir, timeout_seconds=args.timeout)
    else:
        result = run_case(args.run_dir, stimulus=args.stimulus, case_name=args.case_name,
                          mode=args.mode, timeout_seconds=args.timeout,
                          packet_stride_samples=args.packet_stride_samples)
    print(json.dumps({k: v for k, v in result.items() if k not in ("sources", "dependencies")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
