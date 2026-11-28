"""Create or verify the SHA256 manifest of this repository.

Usage (from the repository root):
    python verify_manifest.py --write      # create/overwrite MANIFEST.sha256
    python verify_manifest.py              # verify every listed file
    python verify_manifest.py --strict     # additionally reject unlisted files, files > 10 MB
                                           # and forbidden binary artefact types

The manifest lists every shipped source file. Generated outputs, caches and
binary products are skipped. Paths use forward slashes and are relative to the
repository root. Exit code 0 means all listed hashes match.
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MANIFEST = ROOT / "MANIFEST.sha256"

ROOT_SCRATCH = {"work", "build", "verification", "runs", "data", ".Xil"}
PREFIX_SCRATCH = (
    "4_fpga/build/",
    "3_simulation/rtl_cosim/verification/",
    "3_simulation/full_receiver_per/verification/",
    "hardware/openwifi-hw-cf2r2/channel_first/board_impl_",
    "hardware/openwifi-hw-cf2r2/channel_first/board_export_",
    "hardware/openwifi-hw-cf2r2/results/",
    "hardware/openwifi-hw-cf2r2/channel_first/board_route_",
    "hardware/openwifi-hw-cf2r2/channel_first/project/",
    "hardware/openwifi-hw-cf2r2/channel_first/jt_",
    "7_paper_results/figures_out/",
    "3_simulation/system_per_cpp/results/",
    "3_simulation/system_per_cpp/work/",
    "5_board/runs/",
    "5_board/harness/runs/",
)
# Files that the documented simulation flows generate inside the tracked cesim_min tree.
GENERATED_RE = re.compile(r"^3_simulation/system_per_cpp/cesim_min/(ip/openofdm_rx/ip_repo/(.*/)?(sim|hdl)/"
                          r"|ip_sim_generated\.json$|viterbi_v7_0_funcsim\.v$|ce_dpi/(dpi\.a$|xsc\.))")
PART_SCRATCH = {"__pycache__", ".git", "xsim.dir", ".ipynb_checkpoints", "venv", ".venv"}
# AMD-generated functional simulation model; regenerated locally by the user
# (the repository never redistributes vendor simulation products).
LOCAL_ONLY = {
    "3_simulation/full_receiver_per/viterbi_v7_0_funcsim.v",
    # release asset `tgn_af_eval_predictions` (tools/fetch_assets.py --extract writes it here)
    "6_experiments/tgn_af/eval/af_test/predictions.npz",
    # a maintainer's private scrub rules, if kept here (git-ignored; see tools/scrub_paths.py)
    "tools/private_rules.local.json",
}
# Directories that tools/fetch_assets.py fills with release assets (never tracked, see 5_board/.gitignore).
LOCAL_ONLY_PREFIX = (
    "5_board/per_campaign/iq_cohort/",
)
# 5_board/bitstreams/ holds only ASSETS.md in git; .bit/.ltx files placed there (own builds) stay local.
ASSET_DIR_KEEP = {"5_board/bitstreams/": {"5_board/bitstreams/ASSETS.md"}}
# First line of the local .gitignore that fetch_assets.py writes into extraction directories.
FETCH_MARK = "# written by tools/fetch_assets.py"
SKIP_SUFFIXES = {
    ".pyc", ".pyo", ".dcp", ".bit", ".xsa", ".wdb", ".wcfg", ".a", ".o",
    ".obj", ".exe", ".dll", ".jou", ".pb", ".zip", ".log",
}


def is_local_asset(path: Path, rel: str) -> bool:
    """True for files that exist only because a release asset was extracted next to the sources."""
    if rel in LOCAL_ONLY or rel.startswith(LOCAL_ONLY_PREFIX):
        return True
    for prefix, keep in ASSET_DIR_KEEP.items():
        if rel.startswith(prefix) and rel not in keep:
            return True
    if path.name == ".gitignore":
        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                return fh.readline().startswith(FETCH_MARK)
        except OSError:
            return False
    return False


def is_run_product(rel: str) -> bool:
    """True for files below a run directory of a documented flow (never tracked, never listed)."""
    return rel.startswith(PREFIX_SCRATCH) or bool(GENERATED_RE.match(rel))


def iter_files():
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or path == MANIFEST:
            continue
        rel = path.relative_to(ROOT).as_posix()
        parts = rel.split("/")
        if parts[0] in ROOT_SCRATCH or is_run_product(rel):
            continue
        if is_local_asset(path, rel):
            continue
        if any(part in PART_SCRATCH or part.endswith(".runs") for part in parts):
            continue
        if path.suffix.lower() in SKIP_SUFFIXES:
            continue
        yield path, rel


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write() -> int:
    lines = [f"{sha(path)}  {rel}" for path, rel in iter_files()]
    MANIFEST.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))    # LF on every platform (sha256sum -c)
    print(f"wrote {len(lines)} entries to {MANIFEST.name}")
    return 0


MAX_TRACKED_BYTES = 10_000_000
FORBIDDEN_SUFFIXES = {
    ".bit", ".dcp", ".xsa", ".wdb", ".exe", ".dll", ".sdf", ".xdbg", ".dbg", ".obj", ".o", ".a",
    ".saif", ".vcd", ".jou", ".pb", ".log",
}


def strict_findings(listed: set[str]) -> list[str]:
    """Problems that --strict adds on top of the hash comparison."""
    found = []
    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or path == MANIFEST:
            continue
        rel = path.relative_to(ROOT).as_posix()
        parts = rel.split("/")
        if any(part in PART_SCRATCH for part in parts) or parts[0] in ROOT_SCRATCH:
            continue
        if is_local_asset(path, rel) or is_run_product(rel):
            continue
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            found.append("FORBIDDEN-TYPE %s" % rel)
        if path.stat().st_size > MAX_TRACKED_BYTES:
            found.append("TOO-LARGE %s (%d bytes)" % (rel, path.stat().st_size))
    for _path, rel in iter_files():
        if rel not in listed and rel != "verify_manifest.py":
            found.append("UNLISTED %s" % rel)
    return found


def verify(strict: bool = False) -> int:
    if not MANIFEST.is_file():
        print("MANIFEST.sha256 is missing; run with --write first")
        return 2
    bad = missing = checked = 0
    listed: set[str] = set()
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, rel = line.split("  ", 1)
        listed.add(rel)
        path = ROOT / rel
        checked += 1
        if not path.is_file():
            print(f"MISSING {rel}")
            missing += 1
            continue
        actual = sha(path)
        if actual != digest:
            print(f"MISMATCH {rel}\n  expected {digest}\n  actual   {actual}")
            bad += 1
    extra = strict_findings(listed) if strict else []
    for item in extra:
        print(item)
    suffix = f", {len(extra)} strict finding(s)" if strict else ""
    print(f"checked {checked} files: {bad} mismatched, {missing} missing{suffix}")
    return 0 if bad == 0 and missing == 0 and not extra else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="create MANIFEST.sha256")
    parser.add_argument("--strict", action="store_true",
                        help="also fail on unlisted files, files over 10 MB and forbidden artefact types")
    args = parser.parse_args()
    sys.exit(write() if args.write else verify(args.strict))
