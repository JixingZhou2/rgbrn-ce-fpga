"""Shared helpers for the weight-invariance synthesis evidence (task-3).

Pure standard library: the six parameter MEM files are parsed with the exact
$readmemh semantics of the RTL/reference exporter (address tokens @hex, //
comments), and hashed canonically (word values only, formatting ignored).

This module is imported by scripts/hw/export_params.py and
scripts/hw/compare_synth_builds.py; it carries no state and writes nothing.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

# ROM layout of the fixed CF2 RG-BRN core.  Source of truth:
#   hardware/openwifi-hw-cf2r2/channel_first/rtl/arithmetic/ce_core_rtl_defs.vh
#   (CE_ROM_W = 14*64*3, CE_ROM_RS = CE_ROM_ACT = 14*64, CE_ROM_AFF = 15*64,
#    CE_ROM_FP = 2008, CE_ROM_SNR = 128) and
#   3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py::PARAMETER_LAYOUT.
PARAMETER_LAYOUT = (
    ("bnn_weights.mem", 2688, 64),
    ("bnn_rsign.mem", 896, 16),
    ("bnn_rprelu.mem", 896, 48),
    ("bnn_affine.mem", 960, 36),
    ("bnn_fp_layers.mem", 2008, 16),
    ("bnn_snr.mem", 128, 60),
)
PARAMETER_FILES = tuple(name for name, _, _ in PARAMETER_LAYOUT)
PARAMETER_WORDS = sum(depth for _, depth, _ in PARAMETER_LAYOUT)
# Files written next to the MEMs by the frozen exporter (mem2hdr.py output).
NON_MEMORY_PARAMETER_FILES = ("bnn_params.json", "ce_core_params_fx.h")


def sha256_file(path) -> str:
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def posix(path) -> str:
    return str(path).replace("\\", "/")


def parse_mem(path, depth: int, width: int) -> dict:
    """Parse one $readmemh MEM file; validate depth/width and completeness.

    Returns the address-ordered word list plus the file-level facts the
    comparison reports (bytes, lines, tokens, max address, canonical word hash).
    """
    path = Path(path)
    raw = path.read_text(encoding="utf-8")
    words = [None] * depth
    address = 0
    tokens = 0
    max_address = -1
    for line in raw.splitlines():
        line = line.split("//", 1)[0]
        for token in line.split():
            if token.startswith("@"):
                address = int(token[1:], 16)
                continue
            value = int(token, 16)
            if not 0 <= address < depth:
                raise ValueError(f"{path}: address {address} outside ROM depth {depth}")
            if not 0 <= value < (1 << width):
                raise ValueError(f"{path}: word {token} wider than {width} bits")
            if words[address] is not None:
                raise ValueError(f"{path}: address {address} initialized twice")
            words[address] = value
            max_address = max(max_address, address)
            address += 1
            tokens += 1
    unset = sum(1 for word in words if word is None)
    if unset:
        raise ValueError(f"{path}: {unset} of {depth} addresses not initialized")
    return {
        "name": path.name,
        "path": posix(path),
        "bytes": path.stat().st_size,
        "line_count": len(raw.splitlines()),
        "tokens": tokens,
        "depth": depth,
        "width": width,
        "max_address": max_address,
        "words": words,
        "word_sha256": memory_words_sha256(words, width),
    }


def memory_words_sha256(words, width: int) -> str:
    """Canonical parameter identity: word values only, comments/format ignored."""
    digits = (width + 3) // 4
    return sha256_text("".join(f"{word:0{digits}x}\n" for word in words))


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write_json(path, document) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, ensure_ascii=True, allow_nan=False) + "\n",
                    encoding="utf-8", newline="\n")
    return path.resolve()


def write_csv(path, fieldnames, rows) -> Path:
    import csv
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path.resolve()


def mem_directory_sha256(params_dir) -> dict:
    """Aggregate identity of a parameters directory: name -> file sha256."""
    params_dir = Path(params_dir)
    return {path.name: sha256_file(path) for path in sorted(params_dir.iterdir()) if path.is_file()}
