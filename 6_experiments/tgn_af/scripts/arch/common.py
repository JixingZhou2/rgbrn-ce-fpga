"""Shared deterministic helpers for the architecture-independence evidence scripts.

The frozen upstream repository is only read, never written: bytecode caching is
disabled before any upstream module is imported so no __pycache__ appears under
the frozen tree.

All numeric evidence is emitted as JSON/CSV with SHA-256 bindings to the inputs
and to the upstream code that produced it. Paths are written with forward
slashes so the artifacts stay portable between Windows and POSIX hosts.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"

SCHEMA_VERSION = 1
HERE = Path(__file__).resolve()
CAMPAIGN_ROOT = HERE.parents[2]          # 6_experiments/tgn_af
sys.path.append(str(HERE.parents[1]))    # scripts/ (campaign_paths: default output folder, refusal of the tracked tree)
import campaign_paths  # noqa: E402
# Optional research-workspace directory (only used for "existing build" evidence; the
# repository does not need it).  Set RGBRN_WS to a directory that contains
# openwifi-hw-cf2r2/channel_first to enable that part of the audit; None otherwise.
WORKSPACE_ROOT = Path(os.environ["RGBRN_WS"]).resolve() if os.environ.get("RGBRN_WS") else None

# Parameter-memory layout of the fixed RTL core (ce_core_rtl_defs.vh and
# 3_simulation/tools/rtl_export/export_rtl_params.py + hdrparse.py).
PARAMETER_LAYOUT = (
    ("bnn_weights.mem", 2688, 64),
    ("bnn_rsign.mem", 896, 16),
    ("bnn_rprelu.mem", 896, 48),
    ("bnn_affine.mem", 960, 36),
    ("bnn_fp_layers.mem", 2008, 16),
    ("bnn_snr.mem", 128, 60),
)
PARAMETER_WORD_COUNT = sum(depth for _, depth, _ in PARAMETER_LAYOUT)

# The six MEM files are the only parameter artifacts the RTL $readmemh-initialises.
RTL_ACTIVE_FILES = (
    "rtl/arithmetic/ce_bnn_layers.sv",
    "rtl/arithmetic/ce_bnn_prepost.sv",
    "rtl/arithmetic/ce_core_rtl_defs.vh",
    "rtl/arithmetic/ce_snr_pc.sv",
    "rtl/ce_cf_accelerator.sv",
    "rtl/ce_cf_stream.sv",
    "rtl/cf_backend.sv",
    "rtl/cf_binary_pe.sv",
    "rtl/cf_block.sv",
    "rtl/cf_block_shared.sv",
    "rtl/cf_bram.sv",
    "rtl/cf_frontend.sv",
    "rtl/cf_map.sv",
    "rtl/cf_map_spatial.sv",
    "rtl/cf_pkg.sv",
)
RTL_GROUPED_ACTIVE_FILES = tuple(name for name in RTL_ACTIVE_FILES if name != "rtl/cf_block.sv")


def posix(path) -> str:
    """Stable forward-slash representation for JSON evidence."""
    return str(path).replace("\\", "/")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path) -> str:
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def default_campaign_root() -> Path:
    return CAMPAIGN_ROOT


def default_repo_root() -> Path:
    """The repository root (the directory that holds 2_training/, 3_simulation/, hardware/)."""
    candidates = []
    for var in ("RGBRN_REPO", "RGBRN_ROOT"):
        env = os.environ.get(var)
        if env:
            candidates.append(Path(env))
    candidates.extend(HERE.parents)          # this file lives at <root>/6_experiments/tgn_af/scripts/arch
    for candidate in candidates:
        if (candidate / "2_training" / "paper_experiments" / "models.py").is_file():
            return candidate.resolve()
    raise SystemExit("repository root not found; pass --repo-root or set RGBRN_ROOT")


def write_json(path, document) -> Path:
    """Write canonical indented JSON (no NaN) and return the resolved path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, indent=2, ensure_ascii=True, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8", newline="\n")
    return path.resolve()


def write_csv(path, fieldnames, rows) -> Path:
    """Write a deterministic CSV with a stable column order."""
    import csv
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path.resolve()


def utc_now() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def label_from_path(path, fallback="model") -> str:
    """Derive a short label from a checkpoint path (parent directory name)."""
    path = Path(path)
    parent = path.parent.name
    return parent if parent else fallback


# ---------------------------------------------------------------------------
# Upstream imports (read-only)
# ---------------------------------------------------------------------------
class Upstream:
    """Importable view of the frozen upstream code used by the exporters."""

    def __init__(self, repo_root):
        self.repo = Path(repo_root).resolve()
        self.simulation = self.repo / "3_simulation"
        if str(self.simulation) not in sys.path:
            sys.path.insert(0, str(self.simulation))
        self.models = importlib.import_module("paper_experiments.models")
        self.export_cpp = importlib.import_module("paper_experiments.export_cpp")
        self.data = importlib.import_module("paper_experiments.data")
        self.rtl_export_dir = self.simulation / "tools" / "rtl_export"
        if str(self.rtl_export_dir) not in sys.path:
            sys.path.insert(0, str(self.rtl_export_dir))
        self.hdrparse = importlib.import_module("hdrparse")

    def load_checkpoint(self, path):
        return self.models.load_checkpoint(Path(path), device="cpu")

    def rtl_checkpoint_export(self):
        """Load 3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py as a module."""
        path = self.simulation / "rtl_cosim" / "scripts" / "rtl_checkpoint_export.py"
        spec = importlib.util.spec_from_file_location("_rtl_checkpoint_export", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def code_bindings(self) -> dict:
        """Hashes of the upstream code that defines the exported layout."""
        paths = {
            "2_training/paper_experiments/models.py": self.repo / "2_training/paper_experiments/models.py",
            "2_training/paper_experiments/export_cpp.py": self.repo / "2_training/paper_experiments/export_cpp.py",
            "3_simulation/paper_experiments/models.py": self.repo / "3_simulation/paper_experiments/models.py",
            "3_simulation/paper_experiments/export_cpp.py": self.repo / "3_simulation/paper_experiments/export_cpp.py",
            "3_simulation/paper_experiments/data.py": self.repo / "3_simulation/paper_experiments/data.py",
            "3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py": self.repo / "3_simulation/rtl_cosim/scripts/rtl_checkpoint_export.py",
            "3_simulation/tools/export_rtl_parameters.py": self.repo / "3_simulation/tools/export_rtl_parameters.py",
            "3_simulation/tools/rtl_export/export_rtl_params.py": self.simulation / "tools/rtl_export/export_rtl_params.py",
            "3_simulation/tools/rtl_export/export_snr_params.py": self.simulation / "tools/rtl_export/export_snr_params.py",
            "3_simulation/tools/rtl_export/mem2hdr.py": self.simulation / "tools/rtl_export/mem2hdr.py",
            "3_simulation/tools/rtl_export/hdrparse.py": self.simulation / "tools/rtl_export/hdrparse.py",
        }
        hashes, missing = {}, []
        for key, path in paths.items():
            if path.is_file():
                hashes[key] = sha256_file(path)
            else:
                missing.append(key)
        # The 2_training and 3_simulation module copies must be byte-identical,
        # otherwise "the importable copy" would not be the code that trained.
        pairs = (
            ("2_training/paper_experiments/models.py", "3_simulation/paper_experiments/models.py"),
            ("2_training/paper_experiments/export_cpp.py", "3_simulation/paper_experiments/export_cpp.py"),
        )
        copies = {left: hashes.get(left) == hashes.get(right) for left, right in pairs if left in hashes and right in hashes}
        return {"files": hashes, "missing": missing, "training_and_simulation_copies_identical": copies}


def environment() -> dict:
    import numpy
    import torch
    return {
        "python": sys.version.split()[0],
        "numpy": numpy.__version__,
        "torch": torch.__version__,
        "platform": sys.platform,
    }


# ---------------------------------------------------------------------------
# $readmemh parsing (identical semantics to 3_simulation/tools/rtl_export/mem2hdr.py)
# ---------------------------------------------------------------------------
def parse_mem(path, depth, width) -> list:
    """Parse a $readmemh text file into a depth-long list (unset words are 0)."""
    memory = [0] * depth
    address = 0
    with Path(path).open("r", encoding="utf-8") as stream:
        for line in stream:
            line = line.split("//")[0]
            for token in line.split():
                if token.startswith("@"):
                    address = int(token[1:], 16)
                    continue
                value = int(token, 16)
                if not 0 <= address < depth:
                    raise ValueError(f"{path}: address {address} out of range")
                if value >= (1 << width):
                    raise ValueError(f"{path}: word {token} wider than {width} bits")
                memory[address] = value
                address += 1
    return memory


def memory_words_sha256(words, width) -> str:
    """Canonical parameter identity: word values only, comments/timestamps ignored."""
    text = "".join(f"{word:0{(width + 3) // 4}x}\n" for word in words)
    return sha256_bytes(text.encode("ascii"))


def signed_word(value, bits) -> int:
    value &= (1 << bits) - 1
    return value - (1 << bits) if value & (1 << (bits - 1)) else value


# ---------------------------------------------------------------------------
# C header parsing (structure + values; independent of file hashes)
# ---------------------------------------------------------------------------
_DEFINE_RE = re.compile(r"^#define\s+([A-Za-z_][A-Za-z0-9_]*)[ \t]+(.+?)[ \t]*$", re.M)
_ARRAY_RE = re.compile(
    r"static const\s+([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)((?:\[\d+\])+)\s*=\s*\{(.*?)\};",
    re.S,
)


def _define_value(raw: str):
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1]
    numeric = raw.rstrip("UuLl")
    try:
        return int(numeric, 0)
    except ValueError:
        pass
    try:
        return float(raw)
    except ValueError:
        return raw


def parse_header(path) -> dict:
    """Parse an export_cpp float header into defines and typed arrays.

    The returned structure is what a downstream C++ compile would see: symbol
    names, declaration order, C types, dimensions and literal values. It does not
    read the adjacent manifest, so a valid comparison is independent of hashes.
    """
    text = Path(path).read_text(encoding="utf-8")
    defines, arrays, order = {}, {}, []
    for match in _DEFINE_RE.finditer(text):
        name, raw = match.group(1), match.group(2)
        defines[name] = _define_value(raw)
        order.append(("define", name))
    for match in _ARRAY_RE.finditer(text):
        ctype, name, dims, body = match.groups()
        shape = [int(value) for value in re.findall(r"\[(\d+)\]", dims)]
        tokens = [token for token in re.split(r"[,\s]+", body) if token]
        if ctype == "uint64_t":
            values = [int(token.rstrip("ULL").rstrip("ull"), 16) for token in tokens]
        elif ctype == "uint16_t":
            values = [int(token.rstrip("ULL").rstrip("ull"), 16) for token in tokens]
        elif ctype == "int":
            values = [int(token) for token in tokens]
        elif ctype in {"double", "float"}:
            values = [float(token) for token in tokens]
        else:
            raise ValueError(f"unsupported exported C type {ctype} for {name}")
        numel = 1
        for size in shape:
            numel *= size
        if len(values) != numel:
            raise ValueError(f"{name}: {len(values)} literals for declared shape {shape}")
        arrays[name] = {"type": ctype, "shape": shape, "numel": numel, "values": values}
        order.append(("array", name))
    return {"path": posix(Path(path).resolve()), "sha256": sha256_file(path), "defines": defines,
            "arrays": arrays, "declaration_order": order,
            "symbol_count": len(defines) + len(arrays)}


def numeric_delta(left, right) -> dict:
    """Compare two numeric sequences: equality, L1/L2, max absolute difference."""
    import numpy as np
    a = np.asarray(left, dtype=np.float64)
    b = np.asarray(right, dtype=np.float64)
    if a.shape != b.shape:
        return {"shape_mismatch": [list(a.shape), list(b.shape)]}
    difference = a - b
    a_l1 = float(np.abs(a).sum()); b_l1 = float(np.abs(b).sum())
    a_l2 = float(np.sqrt(np.sum(a * a))); b_l2 = float(np.sqrt(np.sum(b * b)))
    l1 = float(np.abs(difference).sum()); l2 = float(np.sqrt(np.sum(difference * difference)))
    denominator = max(a_l2, b_l2, 1e-30)
    return {
        "equal": bool(np.array_equal(a, b)),
        "count": int(a.size),
        "differing_count": int(np.count_nonzero(difference)),
        "l1": l1, "l2": l2,
        "max_abs_diff": float(np.abs(difference).max()) if a.size else 0.0,
        "left_l1": a_l1, "right_l1": b_l1, "left_l2": a_l2, "right_l2": b_l2,
        "relative_l2": l2 / denominator,
    }


def hamming_bits(left, right, width) -> int:
    """Total differing bit count between two sequences of unsigned words."""
    mask = (1 << width) - 1
    return sum(bin((int(a) ^ int(b)) & mask).count("1") for a, b in zip(left, right))
