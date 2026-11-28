"""Paths, hashing and record statistics for the released PS board harness."""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
WORK = REPO / "work"
G3_BIT_SHA = "2a391aa714f60d0362e14f2b771c4e3747e0f8e1808ce1ba338fefc0c66095e2"


def sha256_file(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def assert_output_allowed(path):
    p = Path(path).resolve()
    if p.is_relative_to(REPO) and not p.is_relative_to(WORK):
        raise SystemExit(f"Write run products under {WORK} or outside the checkout")


def assert_ps_input(path, label):
    p = Path(path).resolve()
    if p.is_relative_to(REPO) and not (p.is_relative_to(HERE / "evidence") or p.is_relative_to(WORK)):
        raise SystemExit(f"{label} must come from PS evidence or a local PS run")


def write_json(path, data):
    p = Path(path)
    assert_output_allowed(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8", newline="\n")


def record_stats(records):
    types = {}
    packets = valid = 0
    for r in records:
        t = (r >> 60) & 0xF
        types[t] = types.get(t, 0) + 1
        if t == 2:
            packets += 1
            valid += r & 1
    return {"records": len(records), "types": types, "pkts": packets, "fcs_ok": valid,
            "end": f"{records[-1]:016x}" if records else None}
