#!/usr/bin/env python3
"""fetch_assets.py - list, download, verify, extract or regenerate the release assets.

The large artefacts of this repository (bitstreams, datasets, channel banks, board IQ cohort,
C++ PER result trees, ...) are not stored in git.  They are described in release/assets.json
(name, bytes, SHA-256, download URL, licence, extraction directory and the command that
regenerates them) and distributed as zip archives.  This tool is the single driver:

  python -B tools/fetch_assets.py --list
  python -B tools/fetch_assets.py --verify  [--deep] [--local DIR] [--only ID,ID] [--tier core]
  python -B tools/fetch_assets.py --download [--local DIR]          # uses the GitHub origin or a catalog URL
  python -B tools/fetch_assets.py --extract  [--local DIR]          # verify, then unpack to extract_to
  python -B tools/fetch_assets.py --regenerate ID [--run --yes]     # print (or run) the regeneration steps

--regenerate --run starts a "python ..." step with the interpreter of tools/repo_root.py (RGBRN_PYTHON, CF_PYTHON,
HWAXI_PYTHON, else the one running this file), never with the first `python` on PATH; a step that uses
$env:VIVADO gets the Vivado that tools/repo_root.py resolves.

--verify is fully offline: it only reads the archives found in the local directories and compares
size and SHA-256 with release/assets.json (--deep also checks every member against the archive's own
_ASSET/MEMBERS.sha256 and that listing against assets.json).

Assets of tier "withheld" (the bitstreams) are catalogued but never published.  Without --only, --verify,
--download and --extract handle one only if its archive is found locally and print it as WITHHELD
otherwise (not a failure); --only <id> requires it.

Archives are searched in (first hit wins): every --local DIR, $RGBRN_ASSETS (path list), <repo>/release,
<repo>/work/release_assets and <repo>/../release_assets.  --extract unpacks below the repository root
(or --dest) at the directory given by "extract_to"; files that already exist with identical content are
kept, files that differ are never overwritten without --force.  Extracted directories outside work/ get a
local .gitignore so that downloaded data is never committed by accident.

Exit status: 0 everything requested succeeded; 1 a requested asset is missing or failed verification
(--allow-missing turns "missing" into a warning); 2 usage / IO error.
Standard library only (Python 3.9 or newer); text output is ASCII.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parent.parent
ASSETS_JSON = REPO / "release" / "assets.json"
MARK = "# written by tools/fetch_assets.py - local copies of release assets, never commit"
PLACEHOLDER = re.compile(r"<[^<>\n]+>")
MISSING_HELP = ("missing archives: use --download, copy them to one of the searched directories, "
                "pass --local DIR, or --allow-missing")


# ----------------------------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for blk in iter(lambda: fh.read(1 << 20), b""):
            h.update(blk)
    return h.hexdigest()


def load_catalog(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit("error: cannot read %s: %s" % (path, exc))
    if not isinstance(doc.get("assets"), list):
        raise SystemExit("error: %s has no 'assets' list" % path)
    return doc


def search_dirs(extra: list[str]) -> list[Path]:
    dirs = [Path(d) for d in extra]
    for d in os.environ.get("RGBRN_ASSETS", "").split(os.pathsep):
        if d:
            dirs.append(Path(d))
    dirs += [REPO / "release", REPO / "work" / "release_assets", REPO.parent / "release_assets"]
    seen, out = set(), []
    for d in dirs:
        key = os.path.normcase(os.path.abspath(d))
        if key not in seen:
            seen.add(key)
            out.append(d)
    return out


def find_local(asset: dict, dirs: list[Path]) -> Optional[Path]:
    for d in dirs:
        p = d / asset["file"]
        if p.is_file():
            return p
    return None


def human(n: int) -> str:
    x = float(n)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if x < 1024 or unit == "GiB":
            return "%.1f %s" % (x, unit) if unit != "B" else "%d B" % n
        x /= 1024
    return "%d B" % n


def select(doc: dict, only: str, tier: str) -> list[dict]:
    ids = [x for x in only.split(",") if x]
    known = {a["id"] for a in doc["assets"]}
    for i in ids:
        if i not in known:
            raise SystemExit("error: unknown asset id %r (see --list)" % i)
    out = []
    for a in doc["assets"]:
        if ids and a["id"] not in ids:
            continue
        if not ids and tier != "all" and a.get("tier", "core") != tier:
            continue
        out.append(a)
    return out


def drop_withheld_not_found(assets: list[dict], dirs: list[Path]) -> list[dict]:
    """A withheld archive is never published: unless it was named with --only, it is part of a request only
    when it is found in one of the searched directories."""
    keep = []
    for a in assets:
        if a.get("tier") == "withheld" and find_local(a, dirs) is None:
            print("WITHHELD %-26s %s is not distributed and not found locally: skipped (--only %s requires it)"
                  % (a["id"], a["file"], a["id"]))
            continue
        keep.append(a)
    return keep


# ----------------------------------------------------------------------------------------------
def cmd_list(assets: list[dict], doc: dict) -> int:
    print("release %s   base URL %s" % (doc.get("release_tag", "?"), doc.get("base_url") or "derived from GitHub origin"))
    print("%-26s %-8s %11s  %-36s %s" % ("id", "tier", "bytes", "extract_to", "file"))
    total = 0
    for a in assets:
        total += a["bytes"]
        print("%-26s %-8s %11d  %-36s %s" % (a["id"], a.get("tier", "core"), a["bytes"], a["extract_to"], a["file"]))
    print("total %d bytes (%s) in %d archive(s)" % (total, human(total), len(assets)))
    return 0


def verify_one(a: dict, path: Path, deep: bool) -> tuple[bool, str]:
    size = path.stat().st_size
    if size != a["bytes"]:
        return False, "size %d != %d" % (size, a["bytes"])
    sha = sha256_file(path)
    if sha != a["sha256"]:
        return False, "sha256 %s != %s" % (sha, a["sha256"])
    if not deep:
        return True, "size and sha256 match"
    try:
        with zipfile.ZipFile(path) as z:
            names = {zi.filename for zi in z.infolist() if not zi.is_dir()}
            if "_ASSET/MEMBERS.sha256" not in names:
                return False, "archive has no _ASSET/MEMBERS.sha256"
            listing = z.read("_ASSET/MEMBERS.sha256")
            if hashlib.sha256(listing).hexdigest() != a.get("members_sha256"):
                return False, "member listing differs from assets.json"
            want = {}
            for line in listing.decode("utf-8").splitlines():
                if line.strip():
                    h, _, n = line.partition("  ")
                    want[n] = h
            have = {n for n in names if not n.startswith("_ASSET/")}
            if have != set(want):
                return False, "member set differs from listing (%d vs %d)" % (len(have), len(want))
            for n, h in want.items():
                d = hashlib.sha256()
                with z.open(n) as fh:
                    for blk in iter(lambda: fh.read(1 << 20), b""):
                        d.update(blk)
                if d.hexdigest() != h:
                    return False, "member %s sha256 mismatch" % n
    except zipfile.BadZipFile as exc:
        return False, "bad zip: %s" % exc
    return True, "size, sha256 and all %d member hashes match" % len(want)


def cmd_verify(assets: list[dict], dirs: list[Path], deep: bool, allow_missing: bool) -> int:
    bad = missing = 0
    for a in assets:
        p = find_local(a, dirs)
        if p is None:
            missing += 1
            print("MISSING  %-26s %s" % (a["id"], a["file"]))
            continue
        ok, why = verify_one(a, p, deep)
        print("%-8s %-26s %s (%s)" % ("OK" if ok else "FAILED", a["id"], p, why))
        if not ok:
            bad += 1
    print("verify: %d ok, %d failed, %d missing (of %d)" % (len(assets) - bad - missing, bad, missing, len(assets)))
    if missing and not allow_missing:
        print(MISSING_HELP, file=sys.stderr)
    return 1 if bad or (missing and not allow_missing) else 0


def github_release_base(remote: str, tag: str) -> str:
    """Resolve a public release path from a GitHub clone's HTTPS or SSH origin."""
    scp = re.fullmatch(r"git[@]github\.com:(.+)", remote)
    if scp:
        project = scp.group(1)
    else:
        try:
            parsed = urllib.parse.urlsplit(remote)
        except ValueError:
            return ""
        if (parsed.scheme, parsed.netloc) not in (
            ("https", "github.com"), ("ssh", "git" + "@" + "github.com")
        ) or parsed.query or parsed.fragment:
            return ""
        project = parsed.path.lstrip("/")
    project = project.rstrip("/").removesuffix(".git")
    if not tag or PLACEHOLDER.search(tag) or not re.fullmatch(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+", project):
        return ""
    if project.partition("/")[2] in {".", ".."}:
        return ""
    return f"https://github.com/{project}/releases/download/{urllib.parse.quote(tag, safe='')}"


def clone_origin() -> str:
    try:
        git = subprocess.run(["git", "-C", str(REPO), "remote", "get-url", "origin"],
                             capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return git.stdout.strip() if git.returncode == 0 else ""


def cmd_download(assets: list[dict], dirs: list[Path], dest_dir: Path, tag: str = "") -> int:
    rc = 0
    origin_base: Optional[str] = None
    dest_dir.mkdir(parents=True, exist_ok=True)
    for a in assets:
        p = find_local(a, dirs)
        if p is not None and verify_one(a, p, False)[0]:
            print("have     %-26s %s" % (a["id"], p))
            continue
        url = a.get("url", "")
        if not url or PLACEHOLDER.search(url):
            if a.get("tier") != "withheld":
                if origin_base is None:
                    origin_base = github_release_base(clone_origin(), tag)
                if origin_base:
                    url = origin_base + "/" + urllib.parse.quote(a["file"], safe="")
        if not url or PLACEHOLDER.search(url):
            print("NO-URL   %-26s obtain %s from the release page or use --local with the packaged assets:" %
                  (a["id"], a["file"]))
            for step in a.get("regenerate", []):
                print("           " + step["cmd"])
            rc = 1
            continue
        target = dest_dir / a["file"]
        part = target.with_name(target.name + ".part")
        print("fetch    %-26s %s -> %s" % (a["id"], url, target))
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "rgbrn-fetch-assets/1"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(part, "wb") as out:
                for blk in iter(lambda: resp.read(1 << 20), b""):
                    out.write(blk)
        except (urllib.error.URLError, OSError) as exc:
            print("FAILED   %-26s download error: %s" % (a["id"], exc))
            part.unlink(missing_ok=True)
            rc = 1
            continue
        ok, why = verify_one(a, part, False)
        if not ok:
            print("FAILED   %-26s %s (file deleted)" % (a["id"], why))
            part.unlink(missing_ok=True)
            rc = 1
            continue
        os.replace(part, target)
        print("OK       %-26s %s" % (a["id"], why))
    return rc


def _safe_member(name: str) -> bool:
    p = Path(name)
    return not (p.is_absolute() or ".." in p.parts or name.startswith(("/", "\\")) or ":" in name)


def _write_local_gitignore(target_dir: Path, names: list[str]) -> None:
    """Keep extracted data out of git (a tracked .gitignore of the directory is never modified)."""
    try:
        rel = target_dir.resolve().relative_to(REPO)
    except ValueError:
        return
    if rel.parts and rel.parts[0] == "work":
        return
    gi = target_dir / ".gitignore"
    lines: list[str] = []
    if gi.exists():
        old = gi.read_text(encoding="utf-8").splitlines()
        if not old or old[0] != MARK:
            print("note: %s exists and is not managed by fetch_assets.py; add the extracted names to it yourself" % gi)
            return
        lines = old[1:]
    for n in names:
        entry = "/" + n.rstrip("/") + ("/" if (target_dir / n).is_dir() else "")
        if entry not in lines:
            lines.append(entry)
    if "/.gitignore" not in lines:
        lines.append("/.gitignore")
    gi.write_text(MARK + "\n" + "\n".join(lines) + "\n", encoding="utf-8")


def cmd_extract(assets: list[dict], dirs: list[Path], dest: Path, force: bool, deep: bool, allow_missing: bool) -> int:
    rc = 0
    missing = 0
    meta_dir = dest / "work" / "assets" / "_meta"
    for a in assets:
        p = find_local(a, dirs)
        if p is None:
            print("MISSING  %-26s %s" % (a["id"], a["file"]))
            rc = rc or (0 if allow_missing else 1)
            missing += 1
            continue
        ok, why = verify_one(a, p, deep)
        if not ok:
            print("FAILED   %-26s %s" % (a["id"], why))
            rc = 1
            continue
        target = dest / a["extract_to"]
        with zipfile.ZipFile(p) as z:
            listing = z.read("_ASSET/MEMBERS.sha256").decode("utf-8")
            want = {}
            for line in listing.splitlines():
                if line.strip():
                    h, _, n = line.partition("  ")
                    want[n] = h
            if hashlib.sha256(listing.encode("utf-8")).hexdigest() != a.get("members_sha256"):
                print("FAILED   %-26s member listing differs from assets.json" % a["id"])
                rc = 1
                continue
            conflicts = []
            for n, h in want.items():
                if not _safe_member(n):
                    raise SystemExit("error: unsafe member name %r in %s" % (n, p))
                f = target / n
                if f.exists() and not force and sha256_file(f) != h:
                    conflicts.append(n)
            if conflicts:
                print("FAILED   %-26s %d existing file(s) differ (first: %s); use --force to replace" %
                      (a["id"], len(conflicts), conflicts[0]))
                rc = 1
                continue
            nnew = nkeep = 0
            for n, h in want.items():
                f = target / n
                if f.exists() and sha256_file(f) == h:
                    nkeep += 1
                    continue
                f.parent.mkdir(parents=True, exist_ok=True)
                tmp = f.with_name(f.name + ".part")
                d = hashlib.sha256()
                with z.open(n) as src, open(tmp, "wb") as out:
                    for blk in iter(lambda: src.read(1 << 20), b""):
                        d.update(blk)
                        out.write(blk)
                if d.hexdigest() != h:
                    tmp.unlink(missing_ok=True)
                    raise SystemExit("error: %s: member %s fails its sha256 after extraction" % (a["id"], n))
                os.replace(tmp, f)
                nnew += 1
            meta_dir.mkdir(parents=True, exist_ok=True)
            (meta_dir / (a["id"] + ".MEMBERS.sha256")).write_text(listing, encoding="utf-8")
        tops = sorted({n.split("/")[0] for n in want})
        _write_local_gitignore(target, tops)
        print("OK       %-26s -> %s  (%d written, %d already present)" % (a["id"], target, nnew, nkeep))
    if missing and not allow_missing:
        print(MISSING_HELP, file=sys.stderr)
    return rc


def cmd_regenerate(doc: dict, aid: str, run: bool, yes: bool) -> int:
    a = next((x for x in doc["assets"] if x["id"] == aid), None)
    if a is None:
        print("error: unknown asset id %r" % aid, file=sys.stderr)
        return 2
    print("asset %s (%s)" % (a["id"], a.get("title", "")))
    if a.get("requires"):
        print("requires: " + "; ".join(a["requires"]))
    steps = a.get("regenerate", [])
    for i, s in enumerate(steps, 1):
        print("step %d: %s" % (i, s["cmd"]))
        if s.get("note"):
            print("        %s" % s["note"])
    if not run:
        print("(printed only; add --run --yes to execute after replacing every <placeholder>)")
        return 0
    if not yes:
        print("error: --run needs --yes", file=sys.stderr)
        return 2
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import repo_root
    for i, s in enumerate(steps, 1):
        cmd = s["cmd"]
        if PLACEHOLDER.search(cmd):
            print("error: step %d still contains a <placeholder>; copy the printed command and fill it in" % i,
                  file=sys.stderr)
            return 2
        env = dict(os.environ)
        try:
            if cmd.startswith("python "):     # not the first `python` on PATH
                cmd = '"%s"%s' % (repo_root.python_exe(), cmd[len("python"):])
            if "$env:VIVADO" in cmd:          # an install directory, whichever variable or PATH entry names Vivado
                env["VIVADO"] = str(repo_root.vivado_root())
        except repo_root.ToolNotFound as exc:
            print("error: step %d: %s" % (i, exc), file=sys.stderr)
            return 2
        print("running step %d ..." % i, flush=True)
        if cmd.lstrip().startswith("&") or "$env:" in cmd:
            if cmd.lstrip().startswith('"'):      # PowerShell starts a quoted program path only with the call operator
                cmd = "& " + cmd.lstrip()
            argv = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd]
            r = subprocess.run(argv, cwd=str(REPO), env=env)
        else:
            r = subprocess.run(cmd, cwd=str(REPO), shell=True, env=env)
        if r.returncode:
            print("step %d failed with exit code %d" % (i, r.returncode), file=sys.stderr)
            return 1
    return 0


# ----------------------------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="List, download, verify, extract or regenerate the release assets.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog=__doc__.split("\n\n", 1)[1] if "\n\n" in __doc__ else None)
    g = ap.add_mutually_exclusive_group()
    g.add_argument("--list", action="store_true", help="show the catalogue (default)")
    g.add_argument("--verify", action="store_true", help="offline: check archives found locally against assets.json")
    g.add_argument("--download", action="store_true", help="download missing archives from a catalog URL or the GitHub origin")
    g.add_argument("--extract", action="store_true", help="verify, then unpack archives to their extract_to directory")
    g.add_argument("--regenerate", metavar="ID", help="print (or --run) the regeneration steps of one asset")
    ap.add_argument("--only", default="", help="comma separated asset ids")
    ap.add_argument("--tier", default="all", choices=("all", "core", "optional"))
    ap.add_argument("--local", action="append", default=[], metavar="DIR", help="directory holding the archives (repeatable)")
    ap.add_argument("--catalog", type=Path, default=ASSETS_JSON, help="assets.json (default release/assets.json)")
    ap.add_argument("--dest", type=Path, default=REPO, help="base directory of extract_to (default: repository root)")
    ap.add_argument("--deep", action="store_true", help="also check every archive member (slower)")
    ap.add_argument("--force", action="store_true", help="--extract: replace existing files that differ")
    ap.add_argument("--allow-missing", action="store_true", help="missing archives are a warning, not an error")
    ap.add_argument("--run", action="store_true", help="--regenerate: execute the steps")
    ap.add_argument("--yes", action="store_true", help="--regenerate --run: confirm")
    a = ap.parse_args(argv)

    doc = load_catalog(a.catalog)
    dirs = search_dirs(a.local)
    if a.regenerate:
        return cmd_regenerate(doc, a.regenerate, a.run, a.yes)
    assets = select(doc, a.only, a.tier)
    if not a.only and (a.verify or a.download or a.extract):
        assets = drop_withheld_not_found(assets, dirs)
    if a.verify:
        return cmd_verify(assets, dirs, a.deep, a.allow_missing)
    if a.download:
        target = Path(a.local[0]) if a.local else REPO / "work" / "release_assets"
        return cmd_download(assets, dirs, target, doc.get("release_tag", ""))
    if a.extract:
        return cmd_extract(assets, dirs, a.dest, a.force, a.deep, a.allow_missing)
    return cmd_list(assets, doc)


if __name__ == "__main__":
    sys.exit(main())
