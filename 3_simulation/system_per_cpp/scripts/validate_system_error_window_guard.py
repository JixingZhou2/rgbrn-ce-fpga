"""Small, isolated V2 acceptance checks; never launch a formal campaign."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import system_error_rate_backend as backend
from scripts import system_error_window_guard as guard
from paper_experiments.system_error_metrics import analyze_case
from paper_experiments.cpp_reference import run_reference
from paper_experiments.data import LTS_SIGN, MASK


def save_new(path, result):
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write("\n")


def run_boundary(base):
    base = Path(base).resolve()
    root = base / "guard_original"
    metadata = json.loads((root / "backend.json").read_text(encoding="utf-8"))
    if metadata["status"] != "compiled":
        raise ValueError("Compile guarded Original backend first")
    backend._verify_snapshot(metadata)
    folder = base / "boundary"
    folder.mkdir(exist_ok=False)
    source = base / "window_guard_boundary_tb.sv"
    work = Path(metadata["work"])
    reports = []
    with backend._lock(root):
        reports.append(backend._execute(root, work, folder, "compile_boundary", "xvlog",
            ["--sv", "--work", "xil_defaultlib", str(source)], 120))
        args = list(metadata["commands"]["xelab"])
        args[args.index("--snapshot") + 1] = "window_guard_boundary_behav"
        args[args.index("xil_defaultlib.dot11_tb")] = "xil_defaultlib.window_guard_boundary_tb"
        args[args.index("-log") + 1] = str(folder / "elaborate.log")
        reports.append(backend._execute(root, work, folder, "elaborate_boundary", "xelab", args, 180))
        reports.append(backend._execute(root, work, folder, "simulate_boundary", "xsim",
            ["window_guard_boundary_behav", "-onfinish", "quit", "-tclbatch", "run_all.tcl",
             "-log", str(folder / "simulate.log")], 120))
    log = Path(reports[-1]["log"]).read_text(encoding="utf-8", errors="replace")
    found = [(int(a), int(r)) for a, r in re.findall(r"WINDOW_GUARD_BOUNDARY_PASS addr1=(\d+) rejected=(\d+)", log)]
    passed = found == [(0,1),(7,1),(9,1),(10,0),(11,0)] and "WINDOW_GUARD_BOUNDARY_COMPLETE tests=5 reset_recovery=1" in log
    result = {"passed": passed, "cases": found, "scope": "Actual guarded sync_long module in Xsim, directed acceptance-branch setup; rejected branch idle-valid check for eight clocks; reset recovery",
        "source": str(source), "source_sha256": guard.sha(source),
        "dut_sha256": guard.sha(root / "source/verilog/sync_long.v"),
        "execution": reports, "log_sha256": guard.sha(reports[-1]["log"])}
    save_new(base / "boundary_audit.json", result)
    if not passed:
        raise AssertionError("Directed guard boundary verification failed")
    return result


def _monitor(case):
    log = (case / "simulate.console.log").read_text(encoding="utf-8", errors="replace")
    assert log.count("SYSTEM_WINDOW_GUARD initial_fft_history_window_v2 FOUR_STATE_CHECKS 1") == 1
    matches = re.findall(r"SYSTEM_WINDOW_GUARD_COUNTS rejects=(\d+) accepts=(\d+) fft_inputs=(\d+) fft_outputs=(\d+) ltf_inputs=(\d+) unknowns=(\d+)", log)
    assert len(matches) == 1 and int(matches[0][-1]) == 0
    counts = dict(zip(("rejects", "accepts", "fft_inputs", "fft_outputs", "ltf_inputs", "unknowns"), map(int,matches[0])))
    events = [{"kind": kind, "iq_count": int(iq), "addr1": int(addr), "time_ps": int(t)} for kind,iq,addr,t in
        re.findall(r"SYSTEM_WINDOW_GUARD_(REJECT|ACCEPT) iq_count=(\d+) addr1=(\d+) time_ps=(\d+)", log)]
    assert counts["rejects"] == sum(e["kind"] == "REJECT" for e in events)
    assert counts["accepts"] == sum(e["kind"] == "ACCEPT" for e in events)
    assert "WINDOW_GUARD_UNKNOWN" not in log
    return {"counts": counts, "events": events, "log_sha256": guard.sha(case / "simulate.console.log")}


def cpp_interface(base):
    base = Path(base).resolve()
    case = base / "guard_cpp/cases/clean_binary"
    raw = json.loads((case / "case.json").read_text(encoding="utf-8"))
    assert raw["status"] == "completed" and raw["mode"] == 1 and raw["weights_used"]
    yi = np.loadtxt(case / "ce_y_in.txt", dtype=np.int64)
    hi = np.loadtxt(case / "ce_shadow_h.txt", dtype=np.int64)
    calls = np.unique(yi[:, 0])
    assert len(calls) == 6 and np.array_equal(calls,np.unique(hi[:, 0]))
    y, observed = [], []
    for key in calls:
        rows, outputs = yi[yi[:,0] == key], hi[hi[:,0] == key]
        assert rows.shape == (64,6) and outputs.shape == (64,4)
        assert np.array_equal(rows[:,1],np.arange(64)) and np.array_equal(outputs[:,1],np.arange(64))
        y.append(rows[:,2:])
        observed.append(outputs[:,2] + 1j*outputs[:,3])
    y, observed = np.array(y),np.array(observed)
    ds = {"h1": (y[:,:,0] + 1j*y[:,:,1])*LTS_SIGN,
          "h2": (y[:,:,2] + 1j*y[:,:,3])*LTS_SIGN, "mask": MASK}
    weights = Path(raw["weights"]["source"])
    assert guard.sha(weights) == raw["weights"]["source_sha256"]
    reference = run_reference(ds, base / "interface_reference", precision="double", scale=1.0, weights=weights)
    expected = reference["predictions"]["int16_io"]
    difference = np.stack(((observed-expected).real,(observed-expected).imag))
    result = {"passed": bool(np.array_equal(observed, expected)), "samples": len(calls),
        "max_component_error_lsb": float(abs(difference).max()), "exact_components": int((difference == 0).sum()),
        "total_components": int(difference.size), "checkpoint_binding": raw["weights"]["checkpoint_binding"],
        "precision": "double", "scale": 1, "input_tone_order": "natural bins 0..63; LTS sign divided before reference wrapper",
        "guard_monitor": _monitor(case), "reference": reference["diagnostics"],
        "source_sha256": {str(p):guard.sha(p) for p in (case / "case.json",case / "ce_y_in.txt",case / "ce_shadow_h.txt")}}
    save_new(base / "new_weights_interface_audit.json", result)
    if not result["passed"]:
        raise AssertionError("Actual DPI outputs differ from the new checkpoint's standalone double reference")
    return result


def analyze(base):
    base = Path(base).resolve()
    boundary = json.loads((base / "boundary_audit.json").read_text(encoding="utf-8"))
    interface = json.loads((base / "new_weights_interface_audit.json").read_text(encoding="utf-8"))
    assert boundary["passed"] and interface["passed"]
    records = []
    for worker, method in [("guard_original", "original"), ("guard_cpp", "ls"), ("guard_cpp", "binary")]:
        for prefix, folder in [("clean", "normal_clean"), ("failing", "failing_batch"), ("recovery", "reject_then_clean")]:
            case = base / worker / "cases" / f"{prefix}_{method}"
            raw = json.loads((case / "case.json").read_text(encoding="utf-8"))
            manifest_path = base / "inputs" / folder / "packet_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            assert raw["status"] == "completed" and raw["stimulus_sha256"] == guard.sha(base / "inputs" / folder / "stimulus.txt")
            assert raw["stimulus_sha256"] == manifest["stimulus_sha256"]
            for row in raw["dumps"].values():assert guard.sha(row["path"]) == row["sha256"]
            monitor = _monitor(case)
            metrics = analyze_case(case, manifest, bootstrap_replicates=0)
            if prefix == "clean":
                assert monitor["counts"]["rejects"] == 0
                if method in ("ls", "original"):assert metrics["aggregate"]["packet_errors"] == 0
            else:
                assert any(e["kind"] == "REJECT" and e["addr1"] == 7 for e in monitor["events"])
                if prefix == "recovery":
                    assert len(metrics["per_packet"]) == 3 and metrics["per_packet"][2]["packet_success"]
                    rejected = next(e for e in monitor["events"] if e["kind"] == "REJECT" and e["addr1"] == 7)
                    assert any(e["kind"] == "ACCEPT" and e["iq_count"] > rejected["iq_count"] for e in monitor["events"])
            records.append({"method": method, "input": prefix, "case": str(case),
                "case_sha256": guard.sha(case / "case.json"), "packet_manifest_sha256": guard.sha(manifest_path),
                "monitor": monitor, "aggregate": metrics["aggregate"], "per_packet": metrics["per_packet"]})
    old = base / "evidence/normal_native_clean"
    new = base / "guard_original/cases/clean_original"
    raw = json.loads((new / "case.json").read_text(encoding="utf-8"))
    bridge = {name: guard.sha(old/name) == row["sha256"] for name,row in raw["dumps"].items()}
    assert all(bridge.values())
    result = {"passed": True, "guard_algorithm_id": guard.GUARD_ID,
        "guard_script_sha256": guard.sha(guard.__file__), "boundary": boundary,
        "new_weights_interface_audit": str(base / "new_weights_interface_audit.json"),
        "new_weights_interface_audit_sha256": guard.sha(base / "new_weights_interface_audit.json"),
        "normal_original_raw_equivalence": bridge, "cases": records,
        "limitations": ["Normal historical bridge covers the Original estimator and all retained receiver outputs; BNN numerical output is separately bound to the new weights.",
                        "The guard only rejects initial missing-history underflow; it is not a general FIFO/overflow correction.",
                        "Preflight observations are excluded from formal PER; rejected packets are counted only by ordinary decoder/CRC metrics after complete simulation."]}
    save_new(base / "guard_validation_audit.json", result)
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("boundary", "interface", "analyze"))
    p.add_argument("--run-dir", type=Path, required=True)
    a = p.parse_args()
    result = {"boundary":run_boundary,"interface":cpp_interface,"analyze":analyze}[a.action](a.run_dir)
    print(json.dumps({"passed":result["passed"],"action":a.action}))
