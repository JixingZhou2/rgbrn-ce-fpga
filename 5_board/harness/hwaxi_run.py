#!/usr/bin/env python
"""hwaxi_run.py -- shared driver for the Vivado batch hardware harness.

This module is imported by board_case.py / smoke_check.py.  It never talks to
the board itself: it builds a tiny .bat launcher that runs

    vivado -mode batch -nolog -nojournal -notrace -source <tcl> -tclargs ...

with a HARD timeout, redirects the whole Vivado console to a log file, kills
the full process tree on timeout (taskkill /F /T), and parses the single
"RESULT_JSON: {...}" line that hwaxi_lib.tcl prints.

Only the Python standard library is used (any Python 3.9+ interpreter works).

Vivado discovery order: --vivado argument, $VIVADO, $CF_VIVADO, $HWAXI_VIVADO
(either the path of vivado.bat / vivado / vivado.exe or the Vivado install
directory that contains bin/vivado.bat; its bin folder is accepted too), then
vivado.bat / vivado on PATH.  A --vivado value that names no launcher is an
error: no other Vivado is used in its place.  A variable that names none is
reported and passed over.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time

# Portability: no host path is baked in. Set VIVADO (or CF_VIVADO / HWAXI_VIVADO)
# and HWAXI_PYTHON, or pass --vivado / --python, or put vivado.bat on PATH.
VIVADO_VARIABLES = ("VIVADO", "CF_VIVADO", "HWAXI_VIVADO")
LAUNCHER_NAMES = ("vivado.bat", "vivado", "vivado.exe")      # the only files a value may name
_REPORTED: set = set()
DEFAULT_PYTHON = os.environ.get("HWAXI_PYTHON", sys.executable)
RESULT_PREFIX = "RESULT_JSON: "
CHECK_RE = re.compile(r"^CHECK\s+(\S+)\s+(PASS|FAIL|DRY-RUN)(?::\s*(.*))?$")
RESULT_LINE_RE = re.compile(r"^RESULT:\s*(\S+)\s*$")

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _vivado_launchers(path: str) -> list[str]:
    """A path may be vivado.bat itself, the Vivado install directory or its bin folder."""
    path = (path or "").strip().strip('"')
    if not path:
        return []
    names = ("vivado.bat", "vivado") if os.name == "nt" else ("vivado", "vivado.bat")
    out = [path] + [os.path.join(path, "bin", name) for name in names]
    if os.path.basename(os.path.normpath(path)).lower() == "bin":
        out += [os.path.join(path, name) for name in names]
    return out


def _first_launcher(candidates: list[str]) -> str:
    """First candidate that is a file named vivado.bat / vivado / vivado.exe, absolute; '' when there is none."""
    for c in candidates:
        if c and os.path.basename(c).lower() in LAUNCHER_NAMES and os.path.isfile(c):
            path = os.path.abspath(c)
            if os.name == "nt":      # an install keeps vivado.bat beside the shell script bin\vivado
                bat = os.path.join(os.path.dirname(path), "vivado.bat")
                if os.path.isfile(bat):
                    return bat
            return path
    return ""


def find_vivado(explicit: str | None = None) -> str:
    """Return an existing vivado.bat path.

    Order: explicit argument, $VIVADO, $CF_VIVADO, $HWAXI_VIVADO (launcher, install
    directory or bin folder), then vivado.bat / vivado on PATH.  An explicit
    argument that names no launcher raises: nothing else is searched then.  A set
    variable that names none is reported on stderr when another Vivado is used.
    """
    import shutil

    if explicit:
        candidates = _vivado_launchers(explicit)
        found = _first_launcher(candidates)
        if found:
            return found
        raise FileNotFoundError(
            "--vivado %r names no Vivado launcher (give vivado.bat or the Vivado install directory); tried: %r"
            % (explicit, candidates))
    candidates, passed, found = [], [], ""
    for name in VIVADO_VARIABLES:
        value = os.environ.get(name, "").strip().strip('"')
        if not value:
            continue
        tried = _vivado_launchers(value)
        candidates.extend(tried)
        found, source = _first_launcher(tried), name
        if found:
            break
        passed.append("%s=%s" % (name, value))
    if not found:
        for name in ("vivado.bat", "vivado"):
            on_path = shutil.which(name)
            if on_path:
                found, source = os.path.abspath(on_path), "vivado on PATH"
                break
    if found:
        if passed:
            message = "warning: no Vivado launcher at %s; using %s (%s)" % ("; ".join(passed), found, source)
            if message not in _REPORTED:
                _REPORTED.add(message)
                print(message, file=sys.stderr, flush=True)
        return found
    raise FileNotFoundError(
        "vivado.bat not found; tried: %r (use --vivado PATH, or set VIVADO / CF_VIVADO / "
        "HWAXI_VIVADO to vivado.bat or the Vivado install directory)"
        % (candidates + passed,)
    )


def _quote(arg: str) -> str:
    if arg == "":
        return '""'
    if any(ch in arg for ch in ' \t"&|<>^()'):
        return '"' + arg.replace('"', '""') + '"'
    return arg


def write_launcher(
    *,
    vivado: str,
    tcl_script: str,
    tcl_args: list[str],
    outdir: str,
    name: str,
    log_path: str,
) -> str:
    """Write a .bat that runs one batch-Vivado invocation with output redirected.

    Returns the launcher path.  Usage: run_launcher(launcher, timeout_s).
    """
    os.makedirs(outdir, exist_ok=True)
    launcher = os.path.join(outdir, name + "_launch.bat")
    args = " ".join(_quote(a) for a in tcl_args)
    lines = [
        "@echo off",
        "chcp 65001 >nul",         # the paths below are UTF-8: a checkout or output folder may have a non-ASCII name
        "rem generated by 5_board/harness/hwaxi_run.py",
        "setlocal",
        'cd /d "%s"' % outdir,
        'call "%s" -mode batch -nolog -nojournal -notrace -source "%s" -tclargs %s > "%s" 2>&1'
        % (vivado, tcl_script, args, log_path),
        "exit /b %ERRORLEVEL%",
        "",
    ]
    with open(launcher, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write("\n".join(lines))
    return os.path.abspath(launcher)


def kill_tree(pid: int) -> None:
    """Kill a Windows process and all its children (Vivado + hw_server client)."""
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
        except Exception:
            pass
    else:  # pragma: no cover - the lab is Windows only
        try:
            os.kill(pid, 9)
        except Exception:
            pass


def run_launcher(launcher: str, timeout_s: float, log_path: str) -> dict:
    """Run the launcher with a hard timeout; return status dict.

    On timeout the complete process tree is killed and timed_out is True, so a
    hung hw_axi transaction can never block the lab session forever.
    """
    t0 = time.time()
    proc = subprocess.Popen(
        ["cmd.exe", "/c", launcher],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
        close_fds=True,
    )
    timed_out = False
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        kill_tree(proc.pid)
        try:
            proc.wait(timeout=60)
        except Exception:
            pass
    elapsed = round(time.time() - t0, 2)
    return {
        "timed_out": timed_out,
        "exit_code": None if timed_out else proc.returncode,
        "elapsed_s": elapsed,
        "launcher": os.path.abspath(launcher),
        "log": os.path.abspath(log_path),
        "timeout_s": timeout_s,
    }


def read_text(path: str, limit: int | None = None) -> str:
    """Read a log written by Vivado on Windows (tolerant of encodings)."""
    if not os.path.isfile(path):
        return ""
    with open(path, "rb") as fh:
        data = fh.read()
    if limit is not None and len(data) > limit:
        data = data[:limit]
    if data.startswith(b"\xff\xfe"):
        return data.decode("utf-16", errors="replace")
    if data.startswith(b"\xfe\xff"):
        return data.decode("utf-16-be", errors="replace")
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1", errors="replace")


def parse_result_json(text: str) -> dict | None:
    """Return the last RESULT_JSON object in the Vivado console log, or None."""
    found = None
    for line in text.splitlines():
        line = line.strip()
        if not line.startswith(RESULT_PREFIX):
            continue
        payload = line[len(RESULT_PREFIX):].strip()
        try:
            found = json.loads(payload)
        except json.JSONDecodeError as exc:
            found = {
                "schema": "hwaxi.result/1",
                "status": "ERROR",
                "error": "unparseable RESULT_JSON line (%s): %s" % (exc, payload[:300]),
            }
    return found


def parse_check_lines(text: str) -> list[dict]:
    checks = []
    for line in text.splitlines():
        m = CHECK_RE.match(line.strip())
        if not m:
            continue
        checks.append({"id": m.group(1), "status": m.group(2), "detail": (m.group(3) or "").strip()})
    return checks


def parse_result_line(text: str) -> str | None:
    found = None
    for line in text.splitlines():
        m = RESULT_LINE_RE.match(line.strip())
        if m:
            found = m.group(1)
    return found


def tail(path: str, n: int = 40) -> str:
    text = read_text(path)
    return "\n".join(text.splitlines()[-n:])


def write_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, path)


def sha256_file(path: str) -> str:
    import hashlib

    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def summary_from_result(result: dict | None, checks: list[dict]) -> str:
    if result is None:
        return "no RESULT_JSON produced"
    status = result.get("status", "?")
    ok = sum(1 for c in checks if c["status"] == "PASS")
    bad = sum(1 for c in checks if c["status"] == "FAIL")
    dry = sum(1 for c in checks if c["status"] == "DRY-RUN")
    return "status=%s checks: %d pass, %d fail, %d dry-run" % (status, ok, bad, dry)


def self_test_runner() -> dict:
    """Small self test of the launcher/timeout/parser plumbing (no Vivado)."""
    import tempfile

    out = {}
    out["parse_result_json"] = parse_result_json(
        'noise\nRESULT_JSON: {"schema":"hwaxi.result/1","status":"PASS","checks":[]}\n'
    )
    out["parse_result_json_bad"] = parse_result_json("RESULT_JSON: {broken\n")["status"]
    out["parse_checks"] = parse_check_lines(
        "CHECK tcl_selfcheck PASS: ok\nCHECK status_id FAIL: bad ID\nCHECK x DRY-RUN: planned\n"
    )
    tmp = tempfile.mkdtemp(prefix="hwaxi_selftest_")
    launcher = os.path.join(tmp, "sleeper.bat")
    with open(launcher, "w", encoding="ascii") as fh:
        fh.write("@echo off\r\nping -n 6 127.0.0.1 >nul\r\nexit /b 0\r\n")
    t0 = time.time()
    res = run_launcher(launcher, timeout_s=1.5, log_path=os.path.join(tmp, "sleeper.log"))
    out["timeout_killed"] = bool(res["timed_out"]) and (time.time() - t0) < 30
    ok_launcher = os.path.join(tmp, "ok.bat")
    with open(ok_launcher, "w", encoding="utf-8") as fh:      # the temporary folder may have a non-ASCII name
        fh.write('@echo off\r\nchcp 65001 >nul\r\necho RESULT_JSON: {"status":"PASS"} > "%s"\r\nexit /b 0\r\n'
                 % os.path.join(tmp, "ok.log"))
    res2 = run_launcher(ok_launcher, timeout_s=30, log_path=os.path.join(tmp, "ok.log"))
    out["quick_launcher"] = (not res2["timed_out"]) and res2["exit_code"] == 0
    out["quick_launcher_result"] = parse_result_json(read_text(os.path.join(tmp, "ok.log")))
    return out


if __name__ == "__main__":
    print("hwaxi_run.py self test:")
    print(json.dumps(self_test_runner(), indent=2))

