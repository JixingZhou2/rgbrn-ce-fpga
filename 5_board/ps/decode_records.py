#!/usr/bin/env python3
"""H6: binary record dump (S2MM bytes, little-endian 64-bit words {type[63:60], 0, sample_index[55:32], payload})
-> the record text format of the RTL model and the PS-free harness: 16 lower-case hex digits per line, CRLF.

usage: decode_records.py IN.bin OUT.txt [--check REF.txt] [--require-end] [--json OUT.json]
Exit: 0 ok, 1 mismatch / invalid stream, 2 usage.
"""
from __future__ import annotations

import argparse
import hashlib
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pscommon as P  # noqa: E402


def words_from_bytes(data: bytes) -> list[int]:
    if len(data) % 8:
        raise ValueError("record dump length %d is not a multiple of 8" % len(data))
    return list(struct.unpack("<%dQ" % (len(data) // 8), data))


def text_from_words(words: list[int]) -> bytes:
    return "".join("%016x\r\n" % w for w in words).encode("ascii")


def decode(data: bytes) -> bytes:
    return text_from_words(words_from_bytes(data))


def encode(text: bytes) -> bytes:
    """inverse of decode (used by the round-trip test)"""
    vals = [int(line, 16) for line in text.decode("ascii").split()]
    return struct.pack("<%dQ" % len(vals), *vals)


def check_stream(words: list[int], require_end: bool) -> list[str]:
    errs = []
    if any((w >> 56) & 0xF for w in words):
        errs.append("non-zero bits 59:56")
    if require_end:
        if not words or (words[-1] >> 60) != 0xF:
            errs.append("last record is not END")
        elif ((words[-1] >> 32) & 0xFFFFFF) != (words[-1] & 0xFFFFFF):
            errs.append("END sample index differs from END payload")
        if sum(1 for w in words if (w >> 60) == 0xF) != 1:
            errs.append("END count != 1")
    return errs


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("binary")
    ap.add_argument("text")
    ap.add_argument("--check", default=None)
    ap.add_argument("--require-end", action="store_true")
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)
    data = Path(a.binary).read_bytes()
    words = words_from_bytes(data)
    out = text_from_words(words)
    P.assert_output_allowed(a.text)
    Path(a.text).parent.mkdir(parents=True, exist_ok=True)
    Path(a.text).write_bytes(out)
    errs = check_stream(words, a.require_end)
    identical = None
    if a.check:
        ref = Path(a.check).read_bytes()
        identical = ref == out
        if not identical:
            errs.append("differs from %s" % a.check)
    res = {"schema": "tcas1_psboard.decode_records/1", "binary": a.binary, "text": a.text, "records": len(words),
           "binary_sha256": hashlib.sha256(data).hexdigest(), "text_sha256": hashlib.sha256(out).hexdigest(),
           "check": a.check, "identical": identical, "errors": errs, "stats": P.record_stats(words)}
    if a.json:
        P.write_json(a.json, res)
    print("%d records -> %s sha256 %s%s%s" % (len(words), a.text, res["text_sha256"][:16],
          "" if identical is None else (" identical" if identical else " DIFFERENT"), "" if not errs else " errors: %s" % errs))
    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
