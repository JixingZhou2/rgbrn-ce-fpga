#!/usr/bin/env python3
"""scrub_paths.py - remove workstation-specific strings from text before it is published.

Library and command line tool.  Every file that is copied into this repository from the
research workspace must pass through it, so that absolute workstation paths, the user and
host names, the JTAG cable serial number and similar private strings never appear in a
tracked file.

Modes (exactly one)
    --report   list every substitution that would be made; nothing is written
    --write    rewrite the files in place (refuses the protected research workspaces)
    --check    exit 1 if any private pattern remains (never echoes the private text)
    --copy     copy SRC files/directories to --to DEST, scrubbing text files on the way

Two sets of rules
    generic (always active, built in)
        any absolute path with a drive letter   -> <ABS>/<last path segment>
        e-mail address not on the list          -> <EMAIL>
    private (loaded from an untracked JSON file; nothing private is stored in this repository)
        path prefixes                           -> <WS>, <PYTHON>, <PYTHON_ENV>, <VIVADO_ROOT>,
                                                   <AMD_TOOLS>, <MATLAB_ROOT>, <USER>
        JTAG cable serial, host name, user name -> <JTAG_SERIAL>, <HOST>, <USER>
        protected directories that --write and --copy must not modify
The file is searched in this order: $RGBRN_PRIVATE_RULES, then
tools/private_rules.local.json (git-ignored).  Its format is
    {"literals": {"serial": "...", "host": "...", "host_short": "...", "user": "...",
                  "ws_dir": "...", "proj_dir": "..."},
     "path_rules": [["<drive>:/lower/case/prefix", "<WS>"], ...],
     "protected": ["<absolute directory>", ...]}
Every key is optional.  Maintainers run --check (and the repository checks) with the file in
place; without it only the generic rules apply and a note says so.

Generic installer examples (Xilinx / Program Files / Python3xx / Windows directories on the
C: drive) are kept, as are the upstream copyright e-mail addresses of the shipped licence
headers.  JSON / JSONL files are rewritten in their escaped form and re-parsed afterwards;
a file whose JSON would break is left untouched and reported.  The tool is idempotent.
Extra private literals can be given with --extra-private FILE (one literal per line,
case-insensitive, not shipped).

Usage examples
    python -B tools/scrub_paths.py --report some/dir
    python -B tools/scrub_paths.py --copy SRC_DIR --to staging/x --map results/tgn=6_experiments/tgn_af
    python -B tools/scrub_paths.py --check .
Exit codes: 0 ok, 1 --check found private strings, 2 usage / IO / JSON error.
"""
from __future__ import annotations

import argparse
import bisect
import codecs
import fnmatch
import json
import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Optional, Sequence


# --------------------------------------------------------------------------------------
# Private rules.  They are never stored in the repository: they are read from an untracked
# JSON file (format in the module docstring).
# --------------------------------------------------------------------------------------
RULES_ENV = "RGBRN_PRIVATE_RULES"
LOCAL_RULES_NAME = "private_rules.local.json"
LOCAL_RULES = Path(__file__).resolve().parent / LOCAL_RULES_NAME

# Regexes applied to the normalised ("/", lower-case) text that follows a drive path start:
# generic installer examples of documentation, which are kept.
_C = "c:"      # split so that this file passes its own --check
_KEEP_GENERIC = (
    _C + r"/xilinx(?![a-z0-9_])",
    _C + r"/program files(?: \(x86\))?(?![a-z0-9_])",
    _C + r"/python3\d+(?![a-z0-9_])",
    _C + r"/windows(?![a-z0-9_])",
)


@dataclass(frozen=True)
class PrivateRules:
    """The private part of the rule set.  An empty instance means: generic rules only."""
    literals: tuple = ()      # ((name, text), ...)
    path_rules: tuple = ()    # ((normalised lower-case prefix, placeholder), ...); the longest prefix wins
    protected: tuple = ()     # directories that --write / --copy must not modify
    source: str = "none"      # where the rules came from (no path is printed: it may be private itself)

    @property
    def loaded(self) -> bool:
        return bool(self.literals or self.path_rules or self.protected)


def parse_private_rules(doc: dict, source: str = "given") -> PrivateRules:
    try:
        literals = tuple((str(k), str(v)) for k, v in dict(doc.get("literals", {})).items() if v)
        path_rules = tuple((str(pre).replace("\\", "/").lower(), str(ph)) for pre, ph in doc.get("path_rules", []))
        protected = tuple(str(x) for x in doc.get("protected", []))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ScrubError("private rules file has the wrong format: %s" % type(exc).__name__)
    return PrivateRules(literals, path_rules, protected, source)


def load_private_rules(env: Optional[dict] = None, local: Optional[Path] = None) -> PrivateRules:
    """$RGBRN_PRIVATE_RULES, else tools/private_rules.local.json, else an empty rule set."""
    env = os.environ if env is None else env
    named = env.get(RULES_ENV, "")
    if named:
        path, source = Path(named), "$" + RULES_ENV
        if not path.is_file():
            raise ScrubError("%s names a file that does not exist" % RULES_ENV)
    else:
        path, source = (LOCAL_RULES if local is None else local), "tools/" + LOCAL_RULES_NAME
        if not path.is_file():
            return PrivateRules()
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ScrubError("cannot read the private rules file of %s: %s" % (source, type(exc).__name__))
    return parse_private_rules(doc, source)


UPSTREAM_EMAILS = (
    "xianjun.jiao@imec.be",
    "putaoshu@msn.com",
    "kenneth.wilke@gmail.com",
    "j@w1.fi",
)
ALLOWED_EMAIL_DOMAINS = ("example.com", "example.org", "users.noreply.github.com")
# "@x.<ext>" is a file name, not an address
_NOT_TLD = {
    "py", "tcl", "v", "sv", "vh", "json", "csv", "txt", "md", "h", "c", "cpp", "hpp", "bat", "sh",
    "ps1", "xdc", "mem", "pt", "npz", "npy", "bit", "ltx", "xci", "xml", "yml", "yaml", "toml",
    "log", "rpt", "tex", "pdf", "png", "jpg", "html", "js", "m", "cc", "ini", "cfg", "zip", "so",
}

TEXT_SUFFIXES = {
    ".txt", ".md", ".rst", ".json", ".jsonl", ".ipynb", ".csv", ".tsv", ".ps1", ".psm1", ".psd1",
    ".py", ".tcl", ".xdc", ".sdc", ".sh", ".bat", ".cmd", ".m", ".v", ".sv", ".vh", ".svh",
    ".vhd", ".vhdl", ".c", ".h", ".cpp", ".hpp", ".cc", ".cff", ".yaml", ".yml", ".toml",
    ".cfg", ".ini", ".xml", ".xci", ".mem", ".coe", ".mif", ".rpt", ".tex", ".bib", ".cls",
    ".sty", ".gitignore", ".gitattributes", ".sha256", ".xsdb", ".do",
}
TEXT_NAMES = {"makefile", "license", "notice", "readme", "authors", "copying", ".gitignore",
              ".gitattributes", "requirements.txt"}
BINARY_SUFFIXES = {
    ".pt", ".pth", ".npz", ".npy", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".zip", ".gz", ".zst",
    ".7z", ".bz2", ".xz", ".tar", ".bit", ".dcp", ".xsa", ".wdb", ".exe", ".dll", ".so", ".obj",
    ".o", ".a", ".elf", ".bin", ".sdf", ".pyc", ".ico", ".mat", ".h5", ".hdf5", ".pkl", ".pickle",
}
# Never copied into the repository by --copy (large artefacts / vendor products / logs).
REFUSED_SUFFIXES = {
    ".bit", ".dcp", ".xsa", ".wdb", ".exe", ".dll", ".sdf", ".obj", ".o", ".a", ".elf", ".jou",
    ".pb", ".pyc", ".xdbg", ".dbg", ".saif", ".vcd", ".log", ".backup", ".rpt",
}
SKIP_DIRS = {".git", "__pycache__", ".Xil", "node_modules", ".venv", "venv", ".ipynb_checkpoints"}
JSON_SUFFIXES = {".json", ".jsonl", ".ipynb"}
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
DEFAULT_MAX_COPY_BYTES = 10_000_000  # repository rule: no tracked file larger than 10 MB

_SEG = r"[A-Za-z0-9_.$@%+~*\-]+"


def _path_regex(json_mode: bool) -> "re.Pattern[str]":
    sep = r"(?:(?:\\\\)+|/)" if json_mode else r"(?:\\{1,2}|/)"
    return re.compile(
        r"(?<![A-Za-z0-9_])(?P<drive>[A-Za-z]):(?P<sep0>" + sep + r")"
        r"(?P<tail>" + _SEG + r"(?:" + sep + _SEG + r")*" + sep + r"?)?"
    )


def _split_regex(json_mode: bool) -> "re.Pattern[str]":
    return re.compile(r"(?:\\\\)+|/" if json_mode else r"\\{1,2}|/")


_PATH_RE = {False: _path_regex(False), True: _path_regex(True)}
_SPLIT_RE = {False: _split_regex(False), True: _split_regex(True)}
_EMAIL_RE = re.compile(r"(?<![A-Za-z0-9._%+\-])([A-Za-z0-9._%+\-]+)@([A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.([A-Za-z]{2,}))")


@dataclass
class Sub:
    line: int
    rule: str
    old: str
    new: str


@dataclass
class Violation:
    line: int
    rule: str
    snippet: str  # context with the offending text replaced by "[rule]"


class ScrubError(Exception):
    pass


class _Lines:
    """Lazy 1-based line lookup for one text snapshot (built on first use)."""

    def __init__(self, text: str):
        self.text = text
        self._starts: Optional[list] = None

    def line(self, pos: int) -> int:
        if self._starts is None:
            self._starts = [0] + [m.end() for m in re.finditer("\n", self.text)]
        return bisect.bisect_right(self._starts, pos)


def protected_roots(rules: Optional[PrivateRules] = None) -> list[str]:
    """Directories that must not be modified: from the private rules and from $RGBRN_SCRUB_PROTECT."""
    rules = load_private_rules() if rules is None else rules
    roots = [os.path.normcase(os.path.normpath(p)) for p in rules.protected]
    extra = os.environ.get("RGBRN_SCRUB_PROTECT", "")
    roots += [os.path.normcase(os.path.normpath(p)) for p in extra.split(os.pathsep) if p]
    return roots


def is_protected(path: Path, rules: Optional[PrivateRules] = None) -> bool:
    p = os.path.normcase(os.path.normpath(str(path.resolve())))
    return any(p == r or p.startswith(r + os.sep) for r in protected_roots(rules))


# private literal name -> (rule name, placeholder, case-insensitive scrubbing, whole words only)
_LITERAL_RULES = (
    ("serial", "JTAG_SERIAL", "<JTAG_SERIAL>", True, False),
    ("host", "HOST", "<HOST>", True, False),
    ("host_short", "HOST", "<HOST>", False, True),
    ("user", "USER", "<USER>", True, True),
    ("ws_dir", "WS", "<WS>", True, False),
    ("proj_dir", "WS_PARENT", "<WS_PARENT>", True, False),
)


class Scrubber:
    def __init__(self, maps: Sequence[tuple[str, str]] = (), allow_emails: Iterable[str] = (),
                 keep_generic: bool = True, extra_private: Iterable[str] = (),
                 private: Optional[PrivateRules] = None):
        self.private = load_private_rules() if private is None else private
        self.keep_generic = keep_generic
        self.allow_emails = {e.lower() for e in list(UPSTREAM_EMAILS) + list(allow_emails)}
        self.maps = sorted(
            [([s for s in re.split(r"[\\/]+", p.lower()) if s], r.rstrip("/\\")) for p, r in maps],
            key=lambda x: -len(x[0]))
        self.rules = sorted(((r[0].split("/"), r[1]) for r in self.private.path_rules), key=lambda x: -len(x[0]))
        self.keep = [re.compile(k) for k in _KEEP_GENERIC]
        self.extra = [e for e in (x.strip() for x in extra_private) if e]
        lits = dict(self.private.literals)
        # (rule name, literal text) of the private literals that are present
        self.literals = [(rule, lits[name]) for name, rule, _repl, _ci, _word in _LITERAL_RULES if lits.get(name)]
        self.binary_literals = [(rule, lits[name]) for name, rule, _repl, _ci, _word in _LITERAL_RULES
                                if lits.get(name) and name != "host_short"]   # too short for binary files
        # (rule name, compiled regex, replacement) - applied to remaining text
        self.words = []
        for name, rule, repl, ci, word in _LITERAL_RULES:
            if not lits.get(name):
                continue
            rx = re.escape(lits[name])
            if word:
                rx = r"(?<![A-Za-z0-9])" + rx + r"(?![A-Za-z0-9])"
            self.words.append((rule, re.compile(rx, re.I if ci else 0), repl))
        for lit in self.extra:
            self.words.append(("EXTRA", re.compile(re.escape(lit), re.I), "<PRIVATE>"))

    # ---- scrubbing -------------------------------------------------------------------
    def _path_sub(self, m: "re.Match[str]", text: str, json_mode: bool, subs: list, lines: "_Lines") -> str:
        whole = m.group(0)
        split = _SPLIT_RE[json_mode]
        drive = m.group("drive")
        tail = m.group("tail") or ""
        trailing_dot = ""
        while tail.endswith("."):
            tail = tail[:-1]
            trailing_dot += "."
        parts = split.split(tail) if tail else []
        trailing_sep = bool(parts) and parts[-1] == ""
        segs = [s for s in parts if s != ""]
        lead_only_sep = not tail  # drive root only, no directory part
        norm_segs = [drive.lower() + ":"] + [s.lower() for s in segs]
        if self.keep_generic:
            ctx = re.sub(r"(?:\\\\|\\|/)+", "/", text[m.start(): m.start() + 160]).lower()
            if any(k.match(ctx) for k in self.keep):
                return whole
        new = None
        rule = "ABS"
        for prefix, ph in self.rules:
            n = len(prefix)
            if norm_segs[:n] == prefix:
                rule = ph.strip("<>")
                rest = segs[n - 1:]
                if ph == "<WS>":
                    low = [s.lower() for s in rest]
                    for mp, repl in self.maps:
                        if low[:len(mp)] == mp:
                            rest = rest[len(mp):]
                            ph = repl
                            rule = "WS->map"
                            break
                new = ph + ("/" + "/".join(rest) if rest else "")
                if trailing_sep:
                    new += "/"
                break
        if new is None:
            if segs:
                new = "<ABS>/" + segs[-1] + ("/" if trailing_sep else "")
            else:
                new = "<ABS>/" if (lead_only_sep or trailing_sep or m.group("sep0")) else "<ABS>"
        new += trailing_dot
        if new != whole:
            subs.append(Sub(lines.line(m.start()), rule, whole, new))
        return new

    def scrub_text(self, text: str, json_mode: bool = False) -> tuple[str, list[Sub]]:
        subs: list[Sub] = []
        src = text
        lines = _Lines(src)
        text = _PATH_RE[json_mode].sub(lambda m: self._path_sub(m, src, json_mode, subs, lines), src)
        lines = _Lines(text)

        def email_sub(m: "re.Match[str]") -> str:
            addr = m.group(0)
            if addr.lower() in self.allow_emails or m.group(3).lower() in _NOT_TLD:
                return addr
            if m.group(2).lower() in ALLOWED_EMAIL_DOMAINS:
                return addr
            subs.append(Sub(lines.line(m.start()), "EMAIL", addr, "<EMAIL>"))
            return "<EMAIL>"

        text = _EMAIL_RE.sub(email_sub, text)
        for rule, rx, repl in self.words:
            lines = _Lines(text)

            def word_sub(m: "re.Match[str]", rule=rule, repl=repl, lines=lines) -> str:
                subs.append(Sub(lines.line(m.start()), rule, m.group(0), repl))
                return repl

            text = rx.sub(word_sub, text)
        subs.sort(key=lambda s: s.line)
        return text, subs

    # ---- checking --------------------------------------------------------------------
    def find_violations(self, text: str, json_mode: bool = False) -> list[Violation]:
        out: list[Violation] = []
        lines = text.split("\n")

        def add(pos: int, end: int, rule: str) -> None:
            ln = text.count("\n", 0, pos)
            line = lines[ln]
            col = pos - (text.rfind("\n", 0, pos) + 1)
            snip = line[:col] + "[" + rule + "]" + line[col + (end - pos):]
            for other, lit in self.literals + [("EXTRA", e) for e in self.extra]:    # never echo a second literal
                snip = re.sub(re.escape(lit), "[" + other + "]", snip, flags=re.I)
            out.append(Violation(ln + 1, rule, snip[:160]))

        for rule, lit in self.literals:
            for m in re.finditer(re.escape(lit), text, re.I):
                add(m.start(), m.end(), rule)
        for lit in self.extra:
            for m in re.finditer(re.escape(lit), text, re.I):
                add(m.start(), m.end(), "EXTRA")
        for m in _PATH_RE[json_mode].finditer(text):
            if self.keep_generic:
                ctx = re.sub(r"(?:\\\\|\\|/)+", "/", text[m.start(): m.start() + 160]).lower()
                if any(k.match(ctx) for k in self.keep):
                    continue
            add(m.start(), m.end(), "ABS_PATH")
        for m in _EMAIL_RE.finditer(text):
            addr = m.group(0)
            if addr.lower() in self.allow_emails or m.group(3).lower() in _NOT_TLD:
                continue
            if m.group(2).lower() in ALLOWED_EMAIL_DOMAINS:
                continue
            add(m.start(), m.end(), "EMAIL")
        out.sort(key=lambda v: v.line)
        return out

    def find_binary_hits(self, data: bytes) -> list[str]:
        rules = []
        lits = self.binary_literals + [("EXTRA", e) for e in self.extra]
        low = data.lower()
        for rule, lit in lits:
            for enc in ("ascii", "utf-16-le"):
                if lit.lower().encode(enc) in low:
                    rules.append(rule)
                    break
        return rules


# --------------------------------------------------------------------------------------
# file handling
# --------------------------------------------------------------------------------------
def decode_bytes(raw: bytes) -> tuple[str, str]:
    """Return (text, encoding tag) so that encode_text(text, tag) == raw."""
    if raw.startswith(codecs.BOM_UTF8):
        return raw[3:].decode("utf-8"), "utf-8-sig"
    if raw.startswith(codecs.BOM_UTF16_LE):
        return raw[2:].decode("utf-16-le"), "utf-16-le-bom"
    if raw.startswith(codecs.BOM_UTF16_BE):
        return raw[2:].decode("utf-16-be"), "utf-16-be-bom"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1"


def encode_text(text: str, tag: str) -> bytes:
    if tag == "utf-8-sig":
        return codecs.BOM_UTF8 + text.encode("utf-8")
    if tag == "utf-16-le-bom":
        return codecs.BOM_UTF16_LE + text.encode("utf-16-le")
    if tag == "utf-16-be-bom":
        return codecs.BOM_UTF16_BE + text.encode("utf-16-be")
    return text.encode(tag)


def is_json_file(path: Path) -> bool:
    return path.suffix.lower() in JSON_SUFFIXES


def is_text_file(path: Path, head: bytes) -> bool:
    suf = path.suffix.lower()
    if suf in TEXT_SUFFIXES or path.name.lower() in TEXT_NAMES:
        return b"\x00" not in head or head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    if suf in BINARY_SUFFIXES:
        return False
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return True
    return b"\x00" not in head


def _json_ok(text: str, path: Path) -> bool:
    try:
        if path.suffix.lower() == ".jsonl":
            for ln in text.splitlines():
                if ln.strip():
                    json.loads(ln)
        else:
            json.loads(text)
        return True
    except ValueError:
        return False


def scrub_bytes(raw: bytes, path: Path, scrubber: Scrubber) -> tuple[bytes, list[Sub], Optional[str]]:
    """Scrub one text file's bytes.  Returns (new bytes, substitutions, error)."""
    text, tag = decode_bytes(raw)
    jm = is_json_file(path)
    new, subs = scrubber.scrub_text(text, json_mode=jm)
    if new == text:
        return raw, [], None
    if jm and _json_ok(text, path) and not _json_ok(new, path):
        return raw, subs, "json would become invalid; file left unchanged"
    return encode_text(new, tag), subs, None


def iter_files(paths: Iterable[Path], excludes: Sequence[str] = ()) -> Iterable[tuple[Path, Path]]:
    """Yield (file, root-relative path) below every PATH.  A private rules file is never yielded."""
    for base in paths:
        if base.is_file():
            if base.name != LOCAL_RULES_NAME:
                yield base, Path(base.name)
            continue
        for dirpath, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for fn in sorted(filenames):
                if fn == LOCAL_RULES_NAME:
                    continue
                f = Path(dirpath) / fn
                rel = f.relative_to(base)
                relposix = rel.as_posix()
                if any(fnmatch.fnmatch(relposix, g) or fnmatch.fnmatch(fn, g) for g in excludes):
                    continue
                yield f, rel


def _read_head(path: Path, n: int = 8192) -> bytes:
    with open(path, "rb") as fh:
        return fh.read(n)


@dataclass
class FileResult:
    path: str
    subs: list
    error: Optional[str] = None
    changed: bool = False
    skipped: Optional[str] = None
    violations: Optional[list] = None
    binary_hits: Optional[list] = None


def run_scrub(paths: Sequence[Path], scrubber: Scrubber, write: bool, excludes: Sequence[str] = (),
              max_bytes: int = DEFAULT_MAX_BYTES) -> list[FileResult]:
    results = []
    for f, _rel in iter_files(paths, excludes):
        if write and is_protected(f, scrubber.private):
            raise ScrubError("refusing to modify a protected research workspace in place: %s" % f)
        size = f.stat().st_size
        if size > max_bytes:
            results.append(FileResult(str(f), [], skipped="larger than --max-bytes"))
            continue
        head = _read_head(f)
        if not is_text_file(f, head):
            results.append(FileResult(str(f), [], skipped="binary"))
            continue
        raw = f.read_bytes()
        new, subs, err = scrub_bytes(raw, f, scrubber)
        changed = new != raw and err is None
        if write and changed:
            tmp = f.with_name(f.name + ".scrub_tmp")
            tmp.write_bytes(new)
            os.replace(tmp, f)
        results.append(FileResult(str(f), subs, err, changed))
    return results


def run_check(paths: Sequence[Path], scrubber: Scrubber, excludes: Sequence[str] = (),
              max_bytes: int = DEFAULT_MAX_BYTES) -> list[FileResult]:
    results = []
    for f, _rel in iter_files(paths, excludes):
        size = f.stat().st_size
        if size > max_bytes:
            results.append(FileResult(str(f), [], skipped="larger than --max-bytes"))
            continue
        raw = f.read_bytes()
        if is_text_file(f, raw[:8192]):
            text, _tag = decode_bytes(raw)
            vio = scrubber.find_violations(text, json_mode=is_json_file(f))
            results.append(FileResult(str(f), [], violations=vio))
        else:
            hits = scrubber.find_binary_hits(raw)
            results.append(FileResult(str(f), [], binary_hits=hits))
    return results


def run_copy(srcs: Sequence[Path], dest: Path, scrubber: Scrubber, excludes: Sequence[str] = (),
             overwrite: bool = False, dry: bool = False, max_bytes: int = DEFAULT_MAX_COPY_BYTES,
             allow_suffixes: Iterable[str] = ()) -> dict:
    """Copy files through the scrubber.  Existing destination files are kept unless overwrite."""
    if is_protected(dest, scrubber.private):
        raise ScrubError("destination is inside a protected research workspace: %s" % dest)
    summary = {"copied": [], "kept_existing": [], "refused": [], "errors": [], "subs": 0}
    allowed = {s.lower() if s.startswith(".") else "." + s.lower() for s in allow_suffixes}
    single_file = len(srcs) == 1 and srcs[0].is_file() and (dest.suffix != "" and not dest.is_dir())
    for src in srcs:
        for f, rel in iter_files([src], excludes):
            target = dest if single_file else dest / rel
            suf = f.suffix.lower()
            if (suf in REFUSED_SUFFIXES and suf not in allowed) or fnmatch.fnmatch(f.name.lower(), "hw_server*"):
                summary["refused"].append((str(f), "forbidden artefact type " + (suf or f.name)))
                continue
            size = f.stat().st_size
            if size > max_bytes:
                summary["refused"].append((str(f), "larger than %d bytes" % max_bytes))
                continue
            if target.exists() and not overwrite:
                summary["kept_existing"].append(str(target))
                continue
            raw = f.read_bytes()
            if is_text_file(f, raw[:8192]):
                new, subs, err = scrub_bytes(raw, f, scrubber)
                if err:
                    summary["errors"].append((str(f), err))
                    continue
                summary["subs"] += len(subs)
            else:
                hits = scrubber.find_binary_hits(raw)
                if hits:
                    summary["refused"].append((str(f), "binary file contains private string(s): " + ",".join(sorted(set(hits)))))
                    continue
                new = raw
            if not dry:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(new)
            summary["copied"].append(str(target))
    return summary


# --------------------------------------------------------------------------------------
# command line
# --------------------------------------------------------------------------------------
_CODE_SUFFIXES = {".py", ".ps1", ".tcl", ".sh", ".bat", ".cmd", ".m"}
_PLACEHOLDER_RE = re.compile(r"<(WS|PYTHON|PYTHON_ENV|VIVADO_ROOT|AMD_TOOLS|MATLAB_ROOT|JTAG_SERIAL|HOST|USER|ABS)>")


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="Remove workstation-specific strings from text files.")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--report", action="store_true", help="list substitutions, write nothing (default)")
    mode.add_argument("--write", action="store_true", help="rewrite files in place")
    mode.add_argument("--check", action="store_true", help="exit 1 if a private pattern remains")
    mode.add_argument("--copy", action="store_true", help="copy PATHs to --to, scrubbing on the way")
    mode.add_argument("--dump-rules", action="store_true", help="print the active rules and exit (shows private prefixes if loaded)")
    ap.add_argument("paths", nargs="*", type=Path)
    ap.add_argument("--files-from", type=Path, metavar="LIST", help="also take the paths listed in this UTF-8 file, one per line")
    ap.add_argument("--require-private-rules", action="store_true",
                    help="exit 2 unless private rules are loaded (maintainer staging steps)")
    ap.add_argument("--to", type=Path, help="destination directory (or file) for --copy")
    ap.add_argument("--dry-run", action="store_true", help="with --copy: plan only")
    ap.add_argument("--overwrite", action="store_true", help="with --copy: replace existing destination files")
    ap.add_argument("--allow-suffix", action="append", default=[], metavar=".EXT",
                    help="with --copy: allow a suffix that is refused by default (for example .rpt)")
    ap.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                    help="skip files whose relative path or name matches (repeatable)")
    ap.add_argument("--map", action="append", default=[], metavar="WS_SUBPATH=REPLACEMENT",
                    help="rewrite a workspace sub-path to a repository-relative path (repeatable)")
    ap.add_argument("--allow-email", action="append", default=[], metavar="ADDR")
    ap.add_argument("--no-keep-generic", action="store_true",
                    help="also rewrite generic installer examples (Xilinx, Program Files, Python3xx, Windows)")
    ap.add_argument("--extra-private", type=Path, metavar="FILE", help="file with extra private literals (one per line)")
    ap.add_argument("--max-bytes", type=int, default=None)
    ap.add_argument("--json", type=Path, metavar="OUT", help="write a machine-readable result")
    ap.add_argument("--quiet", action="store_true")
    return ap.parse_args(argv)


def _build_scrubber(args: argparse.Namespace) -> Scrubber:
    maps = []
    for item in args.map:
        if "=" not in item:
            raise ScrubError("--map expects WS_SUBPATH=REPLACEMENT, got %r" % item)
        a, b = item.split("=", 1)
        maps.append((a, b))
    extra = []
    if args.extra_private:
        extra = args.extra_private.read_text(encoding="utf-8").splitlines()
    return Scrubber(maps=maps, allow_emails=args.allow_email, keep_generic=not args.no_keep_generic,
                    extra_private=extra)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.dump_rules:
            rules = load_private_rules()
            print("private rules: %s" % (rules.source if rules.loaded else "none loaded"))
            for pre, ph in rules.path_rules:
                print("%-60s -> %s" % (pre, ph))
            print("private literals present: %s" % (", ".join(k for k, _v in rules.literals) or "none"))
            print("protected directories: %d" % len(rules.protected))
            print("keep-generic regexes:", list(_KEEP_GENERIC))
            print("whitelisted e-mails:", ", ".join(UPSTREAM_EMAILS))
            return 0
        if args.files_from:
            args.paths = list(args.paths) + [Path(ln) for ln in args.files_from.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not args.paths:
            print("error: no PATH given", file=sys.stderr)
            return 2
        for pth in args.paths:
            if not pth.exists():
                print("error: %s does not exist" % pth, file=sys.stderr)
                return 2
        scrubber = _build_scrubber(args)
        if not scrubber.private.loaded:
            if args.require_private_rules:
                print("error: no private rules loaded (set %s)" % RULES_ENV, file=sys.stderr)
                return 2
            print("note: private rules not loaded (%s / tools/%s): only drive-letter paths and e-mail addresses are handled"
                  % (RULES_ENV, LOCAL_RULES_NAME), file=sys.stderr if not args.check else sys.stdout)
        elif args.check:
            print("private rules loaded from %s" % scrubber.private.source)
        out_json: dict = {}
        if args.check:
            res = run_check(args.paths, scrubber, args.exclude, args.max_bytes or DEFAULT_MAX_BYTES)
            nviol = 0
            for r in res:
                if r.skipped:
                    if not args.quiet:
                        print("skipped %s (%s)" % (r.path, r.skipped))
                    continue
                if r.binary_hits:
                    nviol += 1
                    print("%s: binary file contains [%s]" % (r.path, ",".join(sorted(set(r.binary_hits)))))
                for v in r.violations or []:
                    nviol += 1
                    print("%s:%d: [%s] %s" % (r.path, v.line, v.rule, v.snippet))
            print("check: %d violation(s) in %d file(s)" % (nviol, sum(1 for r in res if not r.skipped)))
            out_json = {"violations": nviol}
            code = 1 if nviol else 0
        elif args.copy:
            if not args.to:
                print("error: --copy needs --to DEST", file=sys.stderr)
                return 2
            sm = run_copy(args.paths, args.to, scrubber, args.exclude, args.overwrite, args.dry_run,
                          args.max_bytes or DEFAULT_MAX_COPY_BYTES, args.allow_suffix)
            if not args.quiet:
                for p in sm["copied"]:
                    print(("would copy " if args.dry_run else "copied ") + p)
                for p in sm["kept_existing"]:
                    print("kept existing " + p)
                for p, why in sm["refused"]:
                    print("REFUSED %s: %s" % (p, why))
                for p, why in sm["errors"]:
                    print("ERROR %s: %s" % (p, why))
            print("copy: %d copied, %d kept existing, %d refused, %d errors, %d substitutions" % (
                len(sm["copied"]), len(sm["kept_existing"]), len(sm["refused"]), len(sm["errors"]), sm["subs"]))
            out_json = sm
            code = 2 if sm["errors"] else 0
        else:
            write = args.write
            res = run_scrub(args.paths, scrubber, write, args.exclude, args.max_bytes or DEFAULT_MAX_BYTES)
            by_rule: dict[str, int] = {}
            nfiles = nsub = 0
            code = 0
            code_placeholders: dict[str, int] = {}
            for r in res:
                if r.skipped:
                    continue
                if r.error:
                    print("ERROR %s: %s" % (r.path, r.error), file=sys.stderr)
                    code = 2
                if r.subs:
                    nfiles += 1
                    for s in r.subs:
                        nsub += 1
                        by_rule[s.rule] = by_rule.get(s.rule, 0) + 1
                        if not args.quiet:
                            print("%s:%d [%s] %s -> %s" % (r.path, s.line, s.rule, s.old, s.new))
                    if Path(r.path).suffix.lower() in _CODE_SUFFIXES:
                        code_placeholders[r.path] = sum(1 for s in r.subs if _PLACEHOLDER_RE.search(s.new))
            print("%s: %d substitution(s) in %d file(s) (%d file(s) scanned)" % (
                "written" if write else "report", nsub, nfiles, sum(1 for r in res if not r.skipped)))
            for rule in sorted(by_rule):
                print("  %-14s %d" % (rule, by_rule[rule]))
            wired = {k: v for k, v in code_placeholders.items() if v}
            if wired:
                print("code files now holding placeholders (wire them to tools/repo_root.py or env vars):")
                for k in sorted(wired):
                    print("  %s (%d)" % (k, wired[k]))
            out_json = {"substitutions": nsub, "by_rule": by_rule,
                        "files": [{"path": r.path, "n": len(r.subs), "error": r.error} for r in res if r.subs or r.error]}
        if args.json:
            args.json.write_text(json.dumps(out_json, indent=2, default=str), encoding="utf-8")
        return code
    except ScrubError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
