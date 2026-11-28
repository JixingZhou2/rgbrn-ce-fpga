#!/usr/bin/env python3
"""Repository checks C1-C28 (no Vivado, no MATLAB, no board, no GPU).

    python -B tools/check_repo.py              # fast tier: static checks and the quick board-free tests (seconds)
    python -B tools/check_repo.py --full       # also the long board-free runs: figures, smoke training, asset hashes, ...
    python -B tools/check_repo.py --only C1,C10 --verbose
    python -B tools/check_repo.py --list
    python -B tools/check_repo.py --full --no-train    # leaves out the CPU smoke training (C11)

Each check prints PASS, FAIL, WARN (informational, never fails the run) or SKIP (a prerequisite is absent, with the
reason).  The exit status is 1 when any check failed.  Hardware checks of the documented flows (Vivado RTL co-simulation,
synthesis, block-design validation, the board) are listed as SKIP with the command that performs them; they are not
run here and nothing in this file starts Vivado, MATLAB, a training run (except the CPU smoke test with --full) or
touches a board.

Output of the checks that run programs goes to a temporary directory outside the repository.
Python 3.9+, standard library only (the --full steps use the packages of requirements.txt).
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT))

import verify_manifest as VM  # noqa: E402  (repository root)

try:
    import repo_root as _rr
    PY = _rr.python_exe()
except Exception:  # pragma: no cover
    PY = os.environ.get("RGBRN_PYTHON") or sys.executable

PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"
SCRATCH_TOP = {"work", ".git", ".Xil", "release_assets"}
SCRATCH_PARTS = {"__pycache__", ".git", ".ipynb_checkpoints", "venv", ".venv", "xsim.dir"}
TEXT_SUFFIXES = {".md", ".txt", ".py", ".ps1", ".sh", ".tcl", ".json", ".csv", ".v", ".sv", ".vh", ".svh", ".cff",
                 ".yml", ".yaml", ".xdc", ".m", ".h", ".cpp", ".mem", ".xci", ".tex", ".bib", ".sha256", ".xsdb"}
ALLOWED_EMAILS_NOTE = "upstream copyright addresses of the openwifi / ISC / OpenOFDM headers (see NOTICE.md)"
FORBIDDEN_SUFFIXES = {".bit", ".dcp", ".xsa", ".wdb", ".exe", ".dll", ".sdf", ".xdbg", ".dbg", ".saif", ".vcd",
                      ".obj", ".o", ".a", ".log", ".jou", ".pb", ".elf", ".ltx"}
MAX_BYTES = 10_000_000
LIM = 6   # how many offending items a detail line lists (--verbose: all)

CHECKS: list = []   # (id, title, tier, fn)
NO_TRAIN = False    # --no-train: C11 is skipped (tools/repro.py check --dry)


def check(cid: str, title: str, tier: str = "fast"):
    def deco(fn):
        CHECKS.append((cid, title, tier, fn))
        return fn
    return deco


# --------------------------------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------------------------------

_FILES: Optional[list] = None


def all_files() -> list:
    """Every file that belongs to the repository tree (excluding work/, caches and extracted release assets)."""
    global _FILES
    if _FILES is None:
        out = []
        for dirpath, dirnames, filenames in os.walk(ROOT):
            rel_dir = Path(dirpath).relative_to(ROOT)
            if rel_dir.parts and rel_dir.parts[0] in SCRATCH_TOP:
                dirnames[:] = []
                continue
            dirnames[:] = sorted(d for d in dirnames if d not in SCRATCH_PARTS)
            for fn in sorted(filenames):
                p = Path(dirpath) / fn
                rel = p.relative_to(ROOT).as_posix()
                if VM.is_local_asset(p, rel) or VM.is_run_product(rel):
                    continue
                out.append((p, rel))
        _FILES = out
    return _FILES


def files_with(*suffixes: str) -> list:
    sfx = {s.lower() for s in suffixes}
    return [(p, r) for p, r in all_files() if p.suffix.lower() in sfx]


def read_text(path: Path) -> Optional[str]:
    try:
        return path.read_bytes().decode("utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def run(argv: list, timeout: int = 900, cwd: Optional[Path] = None, env: Optional[dict] = None) -> tuple:
    e = dict(os.environ)
    e["PYTHONIOENCODING"] = "utf-8"
    if env:
        e.update(env)
    try:
        cp = subprocess.run(argv, cwd=str(cwd or ROOT), env=e, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return 124, "timeout after %d s" % timeout
    out = (cp.stdout or b"").decode("utf-8", "replace") + (cp.stderr or b"").decode("utf-8", "replace")
    return cp.returncode, out


def tail(text: str, n: int = 1) -> str:
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return " | ".join(lines[-n:]) if lines else ""


def tmpdir(tag: str) -> Path:
    base = Path(tempfile.mkdtemp(prefix="rgbrn_check_" + tag + "_"))
    return base


# --------------------------------------------------------------------------------------------------------------
# C1-C6: integrity, privacy, sizes, syntax
# --------------------------------------------------------------------------------------------------------------

@check("C1", "MANIFEST.sha256 verifies; no unlisted, oversized or forbidden files (verify_manifest.py --strict)")
def c1():
    rc, out = run([PY, "-B", str(ROOT / "verify_manifest.py"), "--strict"])
    return (PASS if rc == 0 else FAIL), tail(out, 3 if rc else 1)


@check("C2", "privacy: no workstation path, user / host name, cable serial or foreign e-mail in any tracked file")
def c2():
    td = tmpdir("privacy")
    try:
        lst = td / "files.txt"      # the file list, not the folders: run products are not part of the tree
        lst.write_text("\n".join(str(p) for p, _ in all_files()) + "\n", encoding="utf-8")
        rc, out = run([PY, "-B", str(ROOT / "tools" / "scrub_paths.py"), "--check", "--quiet", "--files-from", str(lst)],
                      timeout=1800)
    finally:
        shutil.rmtree(td, ignore_errors=True)
    detail = tail(out, 4 if rc else 1) + "; whitelisted e-mails: " + ALLOWED_EMAILS_NOTE
    if rc != 0:
        return FAIL, detail
    if "private rules not loaded" in out:
        return WARN, ("generic rules only (drive-letter paths, e-mail addresses); maintainers set RGBRN_PRIVATE_RULES before "
                      "publishing; " + tail(out, 1))
    return PASS, "private and generic rules; " + detail


@check("C3", "no tracked file above 10 MB; no .bit .dcp .xsa .wdb .exe .dll .xdbg .sdf .log or other forbidden type")
def c3():
    bad = []
    for p, rel in all_files():
        sfx = p.suffix.lower()
        if sfx in FORBIDDEN_SUFFIXES:
            bad.append("type " + rel)
        elif p.stat().st_size > MAX_BYTES:
            bad.append("size %s (%d B)" % (rel, p.stat().st_size))
    n = len(all_files())
    total = sum(p.stat().st_size for p, _ in all_files())
    return (PASS if not bad else FAIL), ("%d files, %.1f MB, largest %.2f MB" % (
        n, total / 1e6, max(p.stat().st_size for p, _ in all_files()) / 1e6) if not bad else "; ".join(bad[:LIM]))


@check("C4", "every .py compiles (py_compile) and parses with the grammar of Python 3.11 (tools / paper results: 3.9)")
def c4():
    bad = []
    n = 0
    for p, rel in files_with(".py"):
        src = p.read_bytes()
        n += 1
        try:
            compile(src, rel, "exec", dont_inherit=True)
            fv = (3, 9) if rel.startswith(("tools/", "7_paper_results/", "verify_manifest")) else (3, 11)
            ast.parse(src, filename=rel, feature_version=fv)
        except (SyntaxError, ValueError) as exc:
            bad.append("%s: %s" % (rel, exc))
    return (PASS if not bad else FAIL), ("%d files" % n if not bad else "; ".join(bad[:LIM]))


_PS_PARSE = r"""
param([string]$List)
$bad = 0; $n = 0
foreach ($f in (Get-Content -LiteralPath $List)) {
    $n++
    $tokens = $null; $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) { $bad++; Write-Output ("PSERR " + $f + " : " + $errors[0].Message) }
}
Write-Output ("PSPARSED " + $n + " BAD " + $bad)
"""


@check("C5", "every .ps1 parses with the PowerShell parser (0 errors)")
def c5():
    ps = shutil.which("powershell") or shutil.which("pwsh")
    files = files_with(".ps1")
    if not ps:
        return SKIP, "no PowerShell on PATH (%d .ps1 files)" % len(files)
    td = tmpdir("ps")
    try:
        lst = td / "list.txt"
        lst.write_text("\n".join(str(p) for p, _ in files), encoding="utf-8")
        scr = td / "parse.ps1"
        scr.write_text(_PS_PARSE, encoding="utf-8")
        rc, out = run([ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(scr), str(lst)], timeout=600)
    finally:
        shutil.rmtree(td, ignore_errors=True)
    errs = [ln for ln in out.splitlines() if ln.startswith("PSERR")]
    ok = rc == 0 and not errs and "PSPARSED %d BAD 0" % len(files) in out
    return (PASS if ok else FAIL), ("%d files" % len(files) if ok else "; ".join(errs[:LIM]) or tail(out, 2))


@check("C6", "every .tcl is syntactically complete (Tcl 8.6 'info complete'); the three board Tcl scripts run -dry 1 without hardware")
def c6():
    try:
        import tkinter
        tcl = tkinter.Tcl()
    except Exception as exc:
        return SKIP, "tkinter / Tcl not available: %s" % exc
    bad = []
    files = files_with(".tcl")
    for p, rel in files:
        txt = read_text(p)
        if txt is None or str(tcl.call("info", "complete", txt)) != "1":
            bad.append(rel)
    if bad:
        return FAIL, "incomplete: " + ", ".join(bad[:LIM])
    rc, out = run([PY, "-B", str(ROOT / "5_board" / "harness" / "tcl_check.py")], timeout=300)
    return (PASS if rc == 0 else FAIL), "%d .tcl files; tcl_check.py: %s" % (len(files), tail(out, 1))


# --------------------------------------------------------------------------------------------------------------
# C7-C18: board-free runs
# --------------------------------------------------------------------------------------------------------------

@check("C7", "historical PS-free board harness self test (5_board/harness/self_test.py): all board-free checks pass")
def c7():
    rc, out = run([PY, "-B", str(ROOT / "5_board" / "harness" / "self_test.py")], timeout=600)
    m = re.search(r"(\d+)\s*/\s*(\d+)", out)
    return (PASS if rc == 0 else FAIL), tail(out, 1)


@check("C8", "golden record comparator: self test and golden-vs-golden of the two reference cases")
def c8():
    cmp_py = str(ROOT / "5_board" / "golden" / "compare_records.py")
    rc, out = run([PY, "-B", cmp_py, "--self-test"], timeout=300)
    if rc != 0:
        return FAIL, "self-test: " + tail(out, 2)
    msgs = [tail(out, 1)]
    for case in ("m7_snr22_b000", "m7_snr20_b000"):
        rc, out = run([PY, "-B", cmp_py, "--case", case, "--board",
                       str(ROOT / "5_board" / "golden" / ("golden_%s_records.txt" % case))], timeout=300)
        if rc != 0:
            return FAIL, "%s: %s" % (case, tail(out, 2))
        msgs.append("%s: %s" % (case, tail(out, 1)))
    return PASS, "; ".join(msgs)


@check("C9", "data plots, tables and numbers regenerate in isolation (reproduce_all.py --isolated)", "full")
def c9():
    td = tmpdir("fig")
    try:
        rc, out = run([PY, "-B", str(ROOT / "7_paper_results" / "reproduce_all.py"), "--isolated", "--strict", "--out", str(td / "figures")],
                      timeout=1800)
    finally:
        shutil.rmtree(td, ignore_errors=True)
    done = [ln.strip() for ln in out.splitlines() if ln.startswith(("reproduce_all", "check_numbers", "make_figures"))]
    return (PASS if rc == 0 else FAIL), " | ".join(done) if done else tail(out, 3)


@check("C10", "paper_numbers.json: every number of the paper recomputes from the data bundle (SHA256SUMS verified)")
def c10():
    rc, out = run([PY, "-B", str(ROOT / "7_paper_results" / "tools" / "check_numbers.py"), "--sums"], timeout=600)
    lines = [ln.strip() for ln in out.splitlines() if ln.startswith(("SHA256SUMS", "check_numbers"))]
    return (PASS if rc == 0 else FAIL), " | ".join(lines) if lines else tail(out, 2)


@check("C11", "CPU smoke training passes (run_smoke.py)", "full")
def c11():
    if NO_TRAIN:
        return SKIP, "--no-train given: the smoke test trains on artificial data"
    td = tmpdir("smoke")
    try:
        rc, out = run([PY, "-B", str(ROOT / "2_training" / "run_smoke.py"), "--out", str(td / "smoke")], timeout=1800)
        res = td / "smoke" / "smoke_result.json"
        passed = False
        if res.is_file():
            passed = bool(json.loads(res.read_text(encoding="utf-8")).get("passed"))
    finally:
        shutil.rmtree(td, ignore_errors=True)
    return (PASS if rc == 0 and passed else FAIL), "smoke_result.json passed=%s, exit code %d" % (passed, rc)


def _have_testset() -> bool:
    return (ROOT / "work" / "data" / "test" / "dataset.npz").is_file()


@check("C12", "C++ double / float reference agrees with PyTorch on the TGn-B test set (needs work/data and a compiler)", "full")
def c12():
    if not _have_testset():
        return SKIP, ("work/data/test/dataset.npz absent (download the asset data_tgnb_v3, then python -B tools/repro.py assets "
                      "--only data_tgnb_v3 --mode extract)")
    rc, out = run([PY, "-B", "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                   "from paper_experiments.cpp_reference import find_compiler; find_compiler()", str(ROOT / "3_simulation")])
    if rc != 0 and "No g++ found" in out:     # a CXX that names no file is not skipped: the run below fails on it
        return SKIP, "no C++ compiler (set CXX, put g++ on PATH, or set VIVADO for the MinGW that ships with Vivado)"
    td = tmpdir("cpp")
    try:
        rc, out = run([PY, "-B", str(ROOT / "3_simulation" / "run_cpp_check.py"), "--data", str(ROOT / "work/data/test/dataset.npz"),
                       "--out", str(td / "cpp")], timeout=3600)
    finally:
        shutil.rmtree(td, ignore_errors=True)
    verdict = re.search(r'"passed":\s*(true|false)', out)     # the report the check prints; its end is a path
    if not verdict:
        return (PASS if rc == 0 else FAIL), tail(out, 2)
    failed = [name for name in re.findall(r'"(\w+)":\s*false', out) if name != "passed"]
    detail = "passed=%s, exit code %d" % (verdict.group(1), rc) + (", failed: " + ", ".join(failed) if failed else "")
    return (PASS if rc == 0 else FAIL), detail


@check("C13", "macro NMSE of the shipped checkpoint and the baselines equal the recorded values (3 decimals)", "full")
def c13():
    if not _have_testset():
        return SKIP, "work/data/test/dataset.npz absent (asset data_tgnb_v3)"
    td = tmpdir("eval")
    try:
        rc, out = run([PY, "-B", str(ROOT / "3_simulation" / "run_eval.py"), "--data", str(ROOT / "work/data/test/dataset.npz"),
                       "--checkpoint", str(ROOT / "2_training/checkpoints/paper_model/model.pt"), "--method-name", "tgnb_adapted",
                       "--out", str(td / "ev")], timeout=3600)
        if rc != 0:
            return FAIL, "run_eval: " + tail(out, 2)
        rc, out = run([PY, "-B", str(ROOT / "3_simulation" / "baselines" / "check_macro_nmse.py"), "--macro-csv",
                       str(td / "ev" / "macro_summary.csv"), "--data", str(ROOT / "work/data/test/dataset.npz")], timeout=600)
    finally:
        shutil.rmtree(td, ignore_errors=True)
    return (PASS if rc == 0 else FAIL), tail(out, 2)


for _cid, _title, _cmd in (
    ("C14", "RTL co-simulation: 0 integer mismatches, worst FP64 NMSE about -36.36 dB", "python -B tools/repro.py rtl-sim --run   (Vivado/XSim 2025.2, about 5 min)"),
    ("C15", "CE core 'prepare' stage: 18 memory IPs, SHA-bound inputs", "python -B tools/repro.py synth --stage prepare --run   (Vivado 2025.2)"),
    ("C16", "PS-containing block design validates; V3 MEM binding is reported", "python -B tools/repro.py build-board --weights v3 --stage prepare --run   (Vivado 2025.2)"),
):
    def _mk(cid=_cid, cmd=_cmd):
        def fn():
            return SKIP, "needs Vivado; run: " + cmd
        return fn
    CHECKS.append((_cid, _title, "hardware", _mk()))


@check("C17", "board drivers in plan mode (no JTAG, no Vivado): Tcl dry runs; 160-batch PER cohort prepare-only when the asset is present")
def c17():
    cohort = ROOT / "5_board" / "per_campaign" / "iq_cohort"
    if not cohort.is_dir():
        return SKIP, "iq_cohort not extracted (asset iq_cohort_8x200); the Tcl dry runs are part of C6"
    td = tmpdir("per")
    try:    # --outdir: without it the check would overwrite summary.json of a campaign in work/board_per
        rc, out = run([PY, "-B", str(ROOT / "5_board" / "harness" / "run_per_campaign.py"), "--prepare-only",
                       "--outdir", str(td)], timeout=900)
    finally:
        shutil.rmtree(td, ignore_errors=True)
    # exit code 3 = PREPARED (documented: 0 PASS, 1 FAIL, 2 TIMEOUT/ERROR, 3 DRY_RUN/PREPARED); the plan must hold 160 batches
    ok = rc == 3 and "PREPARED" in out and "160 batches" in out
    return (PASS if ok else FAIL), tail(out, 2)


@check("C18", "release assets: every archive found locally matches release/assets.json (size and SHA-256)", "full")
def c18():
    rc, out = run([PY, "-B", str(ROOT / "tools" / "fetch_assets.py"), "--verify", "--allow-missing", "--deep"], timeout=3600)
    m = re.search(r"verify:\s*(\d+) ok,\s*(\d+) failed,\s*(\d+) missing", out)
    if rc == 0 and m and int(m.group(1)) == 0:
        # nothing was verified: a vacuous pass would hide a missing download directory
        return SKIP, "no release archive found locally (set RGBRN_ASSETS or --local DIR of fetch_assets.py): " + tail(out, 1)
    return (PASS if rc == 0 else FAIL), tail(out, 2)


# --------------------------------------------------------------------------------------------------------------
# C19-C21: documents
# --------------------------------------------------------------------------------------------------------------

_LINK = re.compile(r"(?<!\\)\[(?:[^\]\n]*)\]\(\s*<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\s*\)")
_CODE_SPAN = re.compile(r"`([^`\n]+)`")
# paths that exist only after a run or after a release asset was extracted (documented, never tracked)
_GENERATED = re.compile(r"(iq_cohort|(^|/)build/?$|_build_test|/results/|/verification/|board_impl_|board_export_|figures_out|\.bit$|\.ltx$|(^|/)work/|private_rules\.local\.json$)")
_REF = re.compile(r"^(?:1_dataset_generation|2_training|3_simulation|4_fpga|5_board|6_experiments|7_paper_results|docs|hardware|tools|release|LICENSES)/[A-Za-z0-9_./\-]+$")


def _strip_fences(text: str) -> str:
    out, fence = [], False
    for ln in text.splitlines():
        if ln.lstrip().startswith(("```", "~~~")):
            fence = not fence
            out.append("")
            continue
        out.append("" if fence else ln)
    return "\n".join(out)


@check("C19", "Markdown: no dead relative link; file references in code spans resolve (unresolved ones are listed as a warning)")
def c19():
    dead, refs, nlinks = [], [], 0
    for p, rel in files_with(".md"):
        txt = read_text(p)
        if txt is None:
            dead.append("%s: not UTF-8" % rel)
            continue
        body = _strip_fences(txt)
        for m in _LINK.finditer(body):
            tgt = m.group(1)
            if re.match(r"^[a-z][a-z0-9+.\-]*:", tgt, re.I) or tgt.startswith("#"):
                continue
            nlinks += 1
            path = tgt.split("#", 1)[0].split("?", 1)[0]
            if not path:
                continue
            path = path.replace("%20", " ")
            dest = (p.parent / path)
            if not dest.exists():
                dead.append("%s -> %s" % (rel, tgt))
        for m in _CODE_SPAN.finditer(body):
            tok = m.group(1).strip()
            if _REF.match(tok) and not tok.startswith("work/") and not any(c in tok for c in "<>*{}") \
                    and "..." not in tok and not _GENERATED.search(tok):
                cand = tok.rstrip("/")
                # a reference may be relative to the repository root or to the folder of the document (or a parent of it)
                anchors = [ROOT] + [a for a in p.parents if ROOT in a.parents or a == ROOT]
                if not any((a / cand).exists() for a in anchors):
                    refs.append("%s: `%s`" % (rel, tok))
    if dead:
        return FAIL, "%d dead link(s): %s" % (len(dead), "; ".join(dead[:LIM]))
    if refs:
        return WARN, "%d links ok; %d unresolved file reference(s) in code spans, e.g. %s" % (nlinks, len(refs), "; ".join(refs[:LIM]))
    return PASS, "%d relative links, all resolve; code-span file references resolve" % nlinks


_STALE = [
    (re.compile(r"\bno (?:board )?power measure", re.I), "claims there is no power measurement"),
    (re.compile(r"nothing in this document is a board power", re.I), "claims there is no power measurement"),
    (re.compile(r"\bnot a (?:board )?power measurement", re.I), "claims there is no power measurement"),
    (re.compile(r"private (?:research )?(?:work-?space|research workspace)", re.I), "refers to a private workspace as the home of data"),
    (re.compile(r"retained (?:privately|in the private)", re.I), "data described as retained privately"),
    (re.compile(r"\bTODO\b(?!\.md)"), "TODO marker"),
    (re.compile(r"\+0\.090\s*ns"), "WNS +0.090 ns (the routed report says +0.096 ns)"),
    (re.compile(r"paper'?s FPGA bitstream (?:was )?built with v6", re.I), "paper bitstream attributed to v6"),
    (re.compile(r"\bPL 2\.72", re.I), "power range starts at a value no measurement gives (2.706 / 2.768 / 3.043 W)"),
    (re.compile(r"2\.72\s*-\s*3\.04"), "power range 2.72-3.04 W (the measured states are 2.706 / 2.768 / 3.043 W)"),
    (re.compile(r"(?<![\d.])2\.72\s*W\b"), "power value 2.72 W (no measurement gives it)"),
]
_STALE_SKIP_FILES = {
    "7_paper_results/data/sc_power_summary.md",   # recorded output file, kept as produced (see docs/POWER_MEASUREMENT.md)
    "docs/POWER_MEASUREMENT.md",        # errata section quotes the free-text note of the recorded JSON
    "6_experiments/power/README.md",    # errata sentence quotes the free-text note of the recorded JSON
    "6_experiments/power/SC_POWER_SUMMARY.md",  # recorded output file, kept as produced (see docs/POWER_MEASUREMENT.md)
}
_NOT_REDIST = re.compile(r"not redistributed", re.I)


@check("C20", "statement audit of the Markdown files: no stale 'no power measurement', 'private workspace', TODO, WNS +0.090, v6-paper claims")
def c20():
    hits = []
    n = 0
    for p, rel in files_with(".md"):
        if rel in _STALE_SKIP_FILES:
            continue
        txt = read_text(p)
        if txt is None:
            continue
        n += 1
        for i, ln in enumerate(txt.splitlines(), 1):
            for rx, why in _STALE:
                if rx.search(ln):
                    hits.append("%s:%d %s" % (rel, i, why))
            if _NOT_REDIST.search(ln) and not re.search(r"AMD|vendor|licen[cs]e|Viterbi", ln, re.I):
                hits.append("%s:%d 'not redistributed' without a licence reason" % (rel, i))
    return (PASS if not hits else FAIL), ("%d Markdown files" % n if not hits else "%d hit(s): %s" % (len(hits), "; ".join(hits[:LIM])))


@check("C21", "licence audit: LICENSE and NOTICE.md exist; every .v/.sv/.vh carries an SPDX line or is covered by a NOTICE/LICENSE in its directory chain")
def c21():
    msgs = []
    for need in ("LICENSE", "NOTICE.md", "CITATION.cff", "LICENSES/README.md"):
        if not (ROOT / need).is_file():
            msgs.append("missing " + need)
    spdx = covered = 0
    uncovered = []
    for p, rel in files_with(".v", ".sv", ".vh", ".svh"):
        txt = read_text(p) or ""
        if re.search(r"SPDX-License-Identifier", txt[:4000]):
            spdx += 1
            continue
        d = p.parent
        ok = False
        while True:
            if any(f.name.upper().startswith(("NOTICE", "LICENSE")) for f in d.iterdir() if f.is_file()):
                ok = True
                break
            if d == ROOT:
                break
            d = d.parent
        if ok:
            covered += 1
        else:
            uncovered.append(rel)
    if uncovered:
        msgs.append("%d RTL file(s) without SPDX line or directory-level notice, e.g. %s" % (len(uncovered), uncovered[:LIM]))
    return (PASS if not msgs else FAIL), ("; ".join(msgs) if msgs else "%d RTL files: %d with SPDX, %d covered by directory-level NOTICE/LICENSE" % (spdx + covered, spdx, covered))


# --------------------------------------------------------------------------------------------------------------
# C22-C28: repository-specific consistency
# --------------------------------------------------------------------------------------------------------------

@check("C22", "entry points: repro.py lists its targets and prints the command of every target; run.ps1 and Makefile exist")
def c22():
    rc, out = run([PY, "-B", str(ROOT / "tools" / "repro.py"), "list"])
    if rc != 0:
        return FAIL, "list: " + tail(out, 2)
    targets = [ln.split()[0] for ln in out.splitlines() if ln and not ln.startswith(" ") and not ln.startswith(("Steps", "--print"))]
    bad = []
    for t in targets:
        rc, out = run([PY, "-B", str(ROOT / "tools" / "repro.py"), t, "--print"], timeout=120)
        if rc != 0:
            bad.append("%s (exit %d)" % (t, rc))
    for f in ("run.ps1", "Makefile"):
        if not (ROOT / f).is_file():
            bad.append("missing " + f)
    return (PASS if not bad else FAIL), ("%d targets print their commands" % len(targets) if not bad else "; ".join(bad[:LIM]))


@check("C23", "release/assets.json: valid, sizes add up, every script of a regenerate command exists, extract_to directories are ignored by git")
def c23():
    try:
        cat = json.loads((ROOT / "release" / "assets.json").read_text(encoding="utf-8"))
    except Exception as exc:
        return FAIL, "assets.json: %s" % exc
    assets = cat["assets"]
    bad = []
    tot = 0
    ids = set()
    gi = (ROOT / ".gitignore").read_text(encoding="utf-8") + "\n" + (ROOT / "5_board" / ".gitignore").read_text(encoding="utf-8")
    for a in assets:
        tot += a["bytes"]
        ids.add(a["id"])
        if not re.fullmatch(r"[0-9a-f]{64}", a["sha256"]):
            bad.append("%s: sha256" % a["id"])
        for step in a.get("regenerate", []):
            for tok in re.findall(r"[A-Za-z0-9_./\\\-]+\.(?:py|ps1|tcl)", step["cmd"]):
                tok = tok.replace("\\", "/")
                if tok.startswith("$env") or "<" in tok:
                    continue
                if not (ROOT / tok).is_file():
                    bad.append("%s: %s missing" % (a["id"], tok))
        ex = a["extract_to"]
        if not ex.startswith("work/") and not (ex.startswith("5_board/") or ex.startswith("6_experiments/tgn_af/eval/af_test")):
            bad.append("%s: extract_to %s outside work/" % (a["id"], ex))
    if tot != cat.get("total_bytes"):
        bad.append("total_bytes %s != sum %s" % (cat.get("total_bytes"), tot))
    if "/release/*" not in gi:
        bad.append("release/ not ignored")
    return (PASS if not bad else FAIL), ("%d assets, %.1f MB" % (len(assets), tot / 1e6) if not bad else "; ".join(bad[:LIM]))


@check("C24", "historical PS-free record: WNS +0.096 ns and withheld bitstream hashes agree with the documented catalogue")
def c24():
    wns = re.compile(r"WNS[^|\n]{0,25}?\+0\.09(\d)")
    bad = []
    for p, rel in files_with(".md"):
        if rel in _STALE_SKIP_FILES:
            continue
        lines = (read_text(p) or "").splitlines()
        for i, ln in enumerate(lines):
            m = wns.search(ln)
            if m and m.group(1) != "6" and not re.search(r"\br1\b", " ".join(lines[max(0, i - 3):i + 1])):
                bad.append("%s:%d WNS +0.09%s" % (rel, i + 1, m.group(1)))
    try:
        cat = json.loads((ROOT / "release" / "assets.json").read_text(encoding="utf-8"))
        text = (read_text(ROOT / "5_board" / "bitstreams" / "ASSETS.md") or "").lower()
        for a in cat["assets"]:
            if not a["id"].startswith("bitstream_"):
                continue
            bits = [m for m in a.get("contents", []) if str(m.get("name", "")).lower().endswith(".bit")]
            if not bits:
                bad.append("%s lists no .bit member" % a["id"])
            for m in bits:   # the SHA-256 of the bitstream file itself (not of the archive)
                if m["sha256"].lower() not in text:
                    bad.append("ASSETS.md does not quote the sha256 of the bitstream in %s" % a["id"])
    except Exception as exc:
        bad.append("assets.json: %s" % exc)
    return (PASS if not bad else FAIL), ("consistent" if not bad else "; ".join(bad[:LIM]))


@check("C25", "no mojibake (UTF-8 text re-decoded as cp1252) in text files")
def c25():
    rx = re.compile("%s[%s]|%s%s" % (chr(0xC3), "".join(chr(c) for c in list(range(0x80, 0xC0)) + [0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x201E, 0xD7]), chr(0xE2), chr(0x20AC)))
    bad = []
    for p, rel in all_files():
        if p.suffix.lower() not in (".md", ".txt", ".py", ".ps1", ".sh", ".tcl", ".json", ".csv", ".v", ".sv", ".cff"):
            continue
        txt = read_text(p)
        if txt and rx.search(txt):
            bad.append(rel)
    return (PASS if not bad else FAIL), ("none" if not bad else "; ".join(bad[:LIM]))


@check("C26", "the paper-result folder is self-contained: its data bundle verifies and the tracked tables equal the regenerated ones")
def c26():
    rc, out = run([PY, "-B", str(ROOT / "7_paper_results" / "make_tables.py"), "--check"], timeout=300)
    return (PASS if rc == 0 else FAIL), tail(out, 2)


# --------------------------------------------------------------------------------------------------------------

@check("C27", "PS board records: exact CSI, paired outcomes and power; offline replay harness checks")
def c27():
    board = ROOT / "5_board" / "ps"
    rc, out = run([PY, "-B", str(board / "verify_evidence.py")], timeout=300)
    if rc:
        return FAIL, "verify_evidence.py: " + tail(out, 4)
    evidence_result = tail(out, 1)
    rc, out = run([PY, "-B", str(board / "test_harness.py")], timeout=300)
    if rc == 77:
        return WARN, evidence_result + "; Tcl/Tk not installed (harness checks skipped)"
    return (PASS if rc == 0 else FAIL), evidence_result + "; " + tail(out, 1)


@check("C28", "PS build evidence matches the packaged MEM files and the recorded replay job identities")
def c28():
    evidence = json.loads((ROOT / "4_fpga/evidence/ps_routed.json").read_text(encoding="utf-8"))
    model = ROOT / "hardware/openwifi-hw-cf2r2/channel_first/model"
    jobs = ROOT / "5_board/ps/jobs"
    expected_slack = {"v3": (0.029, 0.006), "mixed": (0.022, 0.010)}
    expected_dirs = {"v3": "params_v3", "mixed": "params_mixed_af"}
    runs = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(jobs.glob("*.json"))
    ]
    findings = []
    for name, (wns, whs) in expected_slack.items():
        record = evidence["builds"][name]
        timing = record["timing"]
        if (timing["wns_ns"], timing["whs_ns"]) != (wns, whs) or any(
            timing[key] != 0 for key in ("setup_failures", "hold_failures", "pulse_width_failures")
        ):
            findings.append(f"{name}: timing evidence mismatch")
        route = record["route"]
        if (record["drc_errors"] or record["bus_skew_min_slack_ns"] < 0
                or route["nets_with_routing_errors"]
                or route["routable_nets"] != route["fully_routed_nets"]):
            findings.append(f"{name}: routing evidence mismatch")
        folder = model / expected_dirs[name]
        checksums = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in folder.glob("bnn_*.mem")
        }
        if len(checksums) != 6 or checksums != record["packaged_weights_sha256"]:
            findings.append(f"{name}: packaged MEM hash mismatch")
        relevant = [job for job in runs if job["weights"] == name]
        if not relevant or any(job["bitstream_sha256"] != record["bitstream_sha256"] for job in relevant):
            findings.append(f"{name}: recorded replay bitstream hash mismatch")
    return (FAIL, "; ".join(findings)) if findings else (PASS, f"12 MEM hashes and {len(runs)} recorded jobs match both PS builds")


def select(args) -> list:
    wanted = {x.strip().upper() for x in args.only.split(",")} if args.only else None
    sel = []
    for cid, title, tier, fn in CHECKS:
        if wanted is not None:
            if cid in wanted:
                sel.append((cid, title, tier, fn))
        elif tier == "fast" or (tier == "full" and args.full) or tier == "hardware":
            sel.append((cid, title, tier, fn))
    return sel


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--full", action="store_true", help="also run the long board-free checks (figures, smoke training, asset hashes, ...)")
    ap.add_argument("--no-train", action="store_true", help="skip C11, the CPU smoke training of --full")
    ap.add_argument("--only", help="comma separated check ids, e.g. C1,C10")
    ap.add_argument("--list", action="store_true", help="list the checks and exit")
    ap.add_argument("--verbose", action="store_true", help="print the full detail text")
    ap.add_argument("--json", type=Path, help="write the results as JSON")
    args = ap.parse_args(argv)
    global LIM, NO_TRAIN
    NO_TRAIN = args.no_train
    if args.verbose:
        LIM = 10 ** 6
    if args.list:
        for cid, title, tier, _ in CHECKS:
            print("%-4s [%s] %s" % (cid, tier, title))
        return 0
    results = []
    n_fail = 0
    for cid, title, tier, fn in select(args):
        t0 = time.time()
        try:
            status, detail = fn()
        except Exception as exc:  # a crashing check is a failing check
            status, detail = FAIL, "check crashed: %r" % (exc,)
        dt = time.time() - t0
        results.append({"id": cid, "title": title, "status": status, "detail": detail, "seconds": round(dt, 1)})
        if status == FAIL:
            n_fail += 1
        shown = detail if args.verbose or len(detail) <= 220 else detail[:217] + "..."
        print("%-4s %-4s %5.1fs  %s" % (cid, status, dt, title))
        if shown:
            print("                    %s" % shown)
        sys.stdout.flush()
    counts = {k: sum(1 for r in results if r["status"] == k) for k in (PASS, FAIL, WARN, SKIP)}
    print("-" * 78)
    print("%d checks: %d PASS, %d FAIL, %d WARN, %d SKIP%s" % (
        len(results), counts[PASS], counts[FAIL], counts[WARN], counts[SKIP], "" if args.full or args.only else "  (fast tier; --full adds the long runs)"))
    if args.json:
        args.json.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
