"""Bind shared-guard/four-state evidence for new-model campaigns only."""
from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import re
import threading

from paper_experiments.data import file_sha256
import run_system_error_rate as legacy

GUARD_ID = "initial_fft_history_window_v2"
_HOOK_LOCK = threading.Lock()


def verify_guard_runtime(log_path):
    text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    if legacy.backend.BAD_LOG.search(text) or "WINDOW_GUARD_UNKNOWN_" in text:
        raise ValueError("Receiver/guard fatal evidence cannot be accepted as a completed packet trial")
    marker = f"SYSTEM_WINDOW_GUARD {GUARD_ID} FOUR_STATE_CHECKS 1"
    if text.count(marker) != 1:
        raise ValueError("Missing or duplicated shared-guard/four-state monitor declaration")
    rows = re.findall(r"SYSTEM_WINDOW_GUARD_COUNTS rejects=(\d+) accepts=(\d+) fft_inputs=(\d+) fft_outputs=(\d+) ltf_inputs=(\d+) unknowns=(\d+)", text)
    if len(rows) != 1:
        raise ValueError("A completed case must have one final guard counter record")
    counts = dict(zip(("rejects", "accepts", "fft_inputs", "fft_outputs", "ltf_inputs", "unknowns"), map(int, rows[0])))
    if counts["unknowns"] != 0:
        raise ValueError("Unknown-valued receiver inputs cannot count as ordinary packet errors")
    for name, event in (("rejects", "REJECT"), ("accepts", "ACCEPT")):
        records = re.findall(r"SYSTEM_WINDOW_GUARD_" + event + r" iq_count=(\d+) addr1=(\d+) time_ps=(\d+)", text)
        if len(records) != counts[name]:
            raise ValueError("Guard event log and final counters disagree")
        if any((int(row[1]) >= 10) if name == "rejects" else (int(row[1]) < 10) for row in records):
            raise ValueError("Runtime guard event violates the declared window boundary")
    return counts


def _evidence(raw, worker_dir):
    worker = Path(worker_dir).resolve()
    output = Path(raw["output_dir"]).resolve()
    if not output.is_relative_to(worker / "cases"):
        raise ValueError("Guard evidence must belong to its assigned backend case")
    log = output / "simulate.console.log"
    if Path(raw.get("execution", {}).get("log", "")).resolve() != log:
        raise ValueError("Guard evidence is not the actual execution console log")
    receipt_path = worker / "window_guard.json"
    receipt = legacy.load(receipt_path)
    backend = legacy.load(worker / "backend.json")
    receipt_sha = file_sha256(receipt_path)
    if receipt.get("guard_algorithm_id") != GUARD_ID or backend.get("window_guard", {}).get("sha256") != receipt_sha:
        raise ValueError("Backend guard receipt/identity is not bound")
    if raw.get("configuration", {}).get("receiver_window_guard") != GUARD_ID or raw["configuration"].get("four_state_fft_ltf_checks") is not True:
        raise ValueError("Raw case lacks the shared guard and four-state checks")
    return dict(schema_version=1, guard_algorithm_id=GUARD_ID,
                guard_source_sha256=receipt["guard_source_sha256"],
                receipt=str(receipt_path), receipt_sha256=receipt_sha,
                log=str(log), log_sha256=file_sha256(log), counts=verify_guard_runtime(log))


def bind_guard_evidence(raw, worker_dir):
    """Bind a newly finished raw case before the legacy runner hashes it."""
    if raw.get("status") != "completed":
        raise ValueError("Only a successfully completed receiver case can receive guard evidence")
    raw_path = Path(raw["output_dir"]) / "case.json"
    try:
        evidence = _evidence(raw, worker_dir)
    except Exception as error:
        # This attempt remains inspectable, but can never be recovered as a
        # successful raw result that bypassed the new validation.
        raw.update(status="failed", guard_evidence_error=str(error))
        legacy.save(raw_path, raw)
        raise
    raw["guard_runtime"] = evidence
    legacy.save(raw_path, raw)
    return raw


def verify_guard_evidence(raw, config, worker_dir):
    """Validate both fresh and recovered raw cases against the frozen campaign."""
    existing = raw.get("guard_runtime")
    if not isinstance(existing, dict):
        raise ValueError("Raw case lacks hash-bound guard evidence; recovery cannot bypass this check")
    expected = _evidence(raw, worker_dir)
    if existing != expected:
        raise ValueError("Guard log, counters, receipt or source binding changed")
    binding = config["backend_guards"][Path(worker_dir).name]
    if expected["receipt"] != binding["receipt"] or expected["receipt_sha256"] != binding["receipt_sha256"] or expected["guard_source_sha256"] != config["guard_script_sha256"]:
        raise ValueError("Guard evidence differs from the frozen campaign")
    return expected["counts"]


@contextmanager
def receiver_guard_hooks():
    """Temporarily wrap this process's legacy callbacks; never edit old sources."""
    if not _HOOK_LOCK.acquire(blocking=False):
        raise RuntimeError("Another guarded receiver execution is active in this process")
    original_run_case = legacy.backend.run_case
    original_verify = legacy._verify_raw_case

    def run_case(worker_dir, *args, **kwargs):
        return bind_guard_evidence(original_run_case(worker_dir, *args, **kwargs), worker_dir)

    def verify(raw, raw_path, case, mode, config, worker_dir):
        original_verify(raw, raw_path, case, mode, config, worker_dir)
        verify_guard_evidence(raw, config, worker_dir)

    legacy.backend.run_case, legacy._verify_raw_case = run_case, verify
    try:
        yield
    finally:
        legacy.backend.run_case, legacy._verify_raw_case = original_run_case, original_verify
        _HOOK_LOCK.release()
