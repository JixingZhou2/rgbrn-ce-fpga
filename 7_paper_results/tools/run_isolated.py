#!/usr/bin/env python3
"""run_isolated.py - run a script and refuse every file read outside the repository (proof of self-containment).

    python -B 7_paper_results/tools/run_isolated.py 7_paper_results/make_figures.py --out some_dir
    python -B 7_paper_results/tools/run_isolated.py 7_paper_results/tools/check_numbers.py --sums
    python -B 7_paper_results/tools/run_isolated.py --allow EXTRA_DIR -- 7_paper_results/make_tables.py --check

A Python audit hook rejects `open` events for paths outside an allow-list: the repository root, the Python installation
(sys.prefix, site-packages), the system root (fonts), the temp directory and the matplotlib config/cache directories.
Child processes (make_figures.py starts one Python per plot) inherit the hook through a generated sitecustomize.py.
The exit code is that of the script, or 99 when a read was refused.
"""
from __future__ import annotations

import os
import runpy
import site
import sys
import tempfile
from pathlib import Path
from typing import Iterable, List

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
ENV_ALLOW = "RGBRN_ISO_ALLOW"
ENV_TOOLS = "RGBRN_ISO_TOOLS"
_denied: List[str] = []


def _norm(p: str) -> str:
    return os.path.normcase(os.path.realpath(p))


def default_allow() -> List[str]:
    out = [str(REPO), sys.prefix, sys.base_prefix, sys.exec_prefix, tempfile.gettempdir()]
    for k in ("SystemRoot", "windir", "MPLCONFIGDIR", "XDG_CACHE_HOME", "XDG_CONFIG_HOME", "LOCALAPPDATA", "TECTONIC_CACHE_DIR"):
        if os.environ.get(k):
            out.append(os.environ[k] if k not in ("LOCALAPPDATA",) else os.path.join(os.environ[k], "matplotlib"))
    home = os.path.expanduser("~")
    out += [os.path.join(home, ".matplotlib"), os.path.join(home, ".cache", "matplotlib"), os.path.join(home, ".config", "matplotlib")]
    try:
        out.append(site.getusersitepackages())
    except Exception:
        pass
    out += [p for p in sys.path if p and os.path.isdir(p) and not _norm(p).startswith(_norm(str(REPO)))
            and ("site-packages" in p or "lib" in os.path.basename(p).lower() or "dlls" in os.path.basename(p).lower())]
    out += [p for p in (os.environ.get(ENV_ALLOW) or "").split(os.pathsep) if p]
    return out


def install(allow: Iterable[str]) -> None:
    roots = [_norm(a) for a in allow if a]

    def hook(event: str, args: tuple) -> None:
        if event != "open":
            return
        target = args[0]
        if isinstance(target, int) or target is None:
            return
        try:
            p = _norm(os.fsdecode(target))
        except Exception:
            return
        if any(p == r or p.startswith(r + os.sep) for r in roots):
            return
        if not os.path.isabs(os.fsdecode(target)) and not os.path.exists(os.fsdecode(target)):
            return                      # relative probe of something that does not exist
        _denied.append(p)
        raise PermissionError("run_isolated: read outside the repository refused: %s" % p)

    sys.addaudithook(hook)


def install_from_env() -> None:
    install(default_allow())


def main(argv: List[str]) -> int:
    allow_extra: List[str] = []
    args = list(argv)
    while args and args[0] in ("--allow", "--"):
        if args[0] == "--":
            args.pop(0)
            break
        args.pop(0)
        allow_extra.append(args.pop(0))
    if not args:
        print(__doc__)
        return 2
    script = Path(args[0]).resolve()
    allow = default_allow() + allow_extra
    # children: a sitecustomize that installs the same hook
    tmp = Path(tempfile.mkdtemp(prefix="rgbrn_iso_"))
    (tmp / "sitecustomize.py").write_text(
        "import os, sys\nsys.path.insert(0, os.environ[%r])\nimport run_isolated\nrun_isolated.install_from_env()\n" % ENV_TOOLS,
        encoding="utf-8")
    os.environ[ENV_TOOLS] = str(HERE)
    os.environ[ENV_ALLOW] = os.pathsep.join(allow_extra)
    os.environ["PYTHONPATH"] = str(tmp) + (os.pathsep + os.environ["PYTHONPATH"] if os.environ.get("PYTHONPATH") else "")
    install(allow + [str(tmp)])
    sys.argv = [str(script)] + args[1:]
    sys.path.insert(0, str(script.parent))
    code = 0
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as e:
        code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    except PermissionError as e:
        print(e, file=sys.stderr)
        code = 99
    if _denied:
        print("run_isolated: %d read(s) outside the repository were refused:" % len(_denied), file=sys.stderr)
        for d in sorted(set(_denied))[:20]:
            print("  " + d, file=sys.stderr)
        code = code or 99
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
