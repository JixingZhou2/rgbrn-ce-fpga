#!/usr/bin/env python3
"""repo_root.py - locate the repository root and the external tools, from any script location.

Import it from a script anywhere in the tree::

    import sys, pathlib
    sys.path.insert(0, str(next(p for p in pathlib.Path(__file__).resolve().parents
                                if (p / "tools" / "repo_root.py").is_file()) / "tools"))
    import repo_root as rr
    root = rr.repo_root()
    python = rr.python_exe()
    vivado_bat = rr.vivado_bat()

or run it as a command to see what resolves on this machine::

    python -B tools/repo_root.py            # table of all settings
    python -B tools/repo_root.py --root     # print one value (also --python --vivado --vivado-bat
                                            #   --matlab --jtag-serial)

Environment variables (first one that is set wins)
    repository root   RGBRN_ROOT, else search upwards for tools/repo_root.py + 1_dataset_generation/
    Python            RGBRN_PYTHON, CF_PYTHON, HWAXI_PYTHON, else the running interpreter
    Vivado            VIVADO, CF_VIVADO, HWAXI_VIVADO (install directory holding bin/vivado.bat; its
                      bin folder or the vivado / vivado.bat inside that folder is accepted too), else
                      vivado on PATH.  A launcher outside such a bin folder (a wrapper script) names no
                      installation here
    MATLAB            MATLAB, MATLAB_ROOT, RGBRN_MATLAB (install directory or matlab.exe),
                      else matlab on PATH
    JTAG cable        RGBRN_JTAG_SERIAL (substring of the hw_target name; empty = first cable)
    research data     RGBRN_WS (only needed to expand the <WS> placeholder in imported scripts)

A Vivado or MATLAB variable that names no installation is passed over (with a warning when another
one is then used).  A value given on a command line (--vivado, --matlab) is resolved with
resolve_vivado / resolve_matlab: when it does not resolve, that is an error and no other
installation is used in its place.  ``--with-vivado PATH`` / ``--with-matlab PATH`` report such a value.

All lookups raise ToolNotFound with a message that names the variables and shows how to set
them; nothing here touches hardware or starts a tool.
"""
from __future__ import annotations

import argparse
import getpass
import os
import shutil
import socket
import sys
from pathlib import Path
from typing import Optional

ENV_ROOT = ("RGBRN_ROOT",)
ENV_PYTHON = ("RGBRN_PYTHON", "CF_PYTHON", "HWAXI_PYTHON")
ENV_VIVADO = ("VIVADO", "CF_VIVADO", "HWAXI_VIVADO")
ENV_MATLAB = ("MATLAB", "MATLAB_ROOT", "RGBRN_MATLAB")
ENV_JTAG = ("RGBRN_JTAG_SERIAL",)
ENV_WS = ("RGBRN_WS",)
VIVADO_LAUNCHERS = ("vivado.bat", "vivado", "vivado.exe")

_IS_WIN = os.name == "nt"


class ToolNotFound(RuntimeError):
    """A required directory, executable or setting could not be resolved."""


def _howto(var: str, example_win: str, example_posix: str) -> str:
    return ("Set it for this session with\n"
            "    PowerShell:  $env:%s = '%s'\n"
            "    bash:        export %s='%s'" % (var, example_win, var, example_posix))


def _first_env(names: tuple[str, ...]) -> tuple[Optional[str], Optional[str]]:
    for n in names:
        v = os.environ.get(n, "").strip().strip('"')
        if v:
            return n, v
    return None, None


def _abs(value) -> Path:
    """A setting as an absolute path (surrounding quotes removed; links and short names are left as written)."""
    return Path(os.path.abspath(os.path.expanduser(str(value).strip().strip('"'))))


_WARNED: set = set()


def _warn_once(message: str) -> None:
    if message not in _WARNED:
        _WARNED.add(message)
        print("warning: " + message, file=sys.stderr)


# ---------------------------------------------------------------------------- repository
def _is_root(p: Path) -> bool:
    return (p / "tools" / "repo_root.py").is_file() and (p / "1_dataset_generation").is_dir()


def repo_root(start: Optional[os.PathLike] = None) -> Path:
    """Root of the repository: $RGBRN_ROOT, else walk up from `start` / this file / cwd."""
    name, val = _first_env(ENV_ROOT)
    if val:
        p = Path(val).expanduser().resolve()
        if not _is_root(p):
            raise ToolNotFound("%s=%s is not a repository root (tools/repo_root.py and "
                               "1_dataset_generation/ not found there)" % (name, p))
        return p
    seeds = []
    if start is not None:
        seeds.append(Path(start))
    seeds += [Path(__file__), Path.cwd()]
    for seed in seeds:
        seed = seed.resolve()
        for cand in [seed] + list(seed.parents):
            if _is_root(cand):
                return cand
    raise ToolNotFound("repository root not found (searched upwards from %s). Run from inside the "
                       "repository or set RGBRN_ROOT." % ", ".join(str(s) for s in seeds))


def repo_path(*parts: str, start: Optional[os.PathLike] = None) -> Path:
    """Path below the repository root, e.g. repo_path('5_board', 'harness')."""
    return repo_root(start).joinpath(*parts)


def work_dir(*parts: str) -> Path:
    """Scratch directory below <root>/work (git-ignored); created on demand."""
    p = repo_root().joinpath("work", *parts)
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---------------------------------------------------------------------------- tools
def python_exe() -> str:
    """Interpreter for child processes: RGBRN_PYTHON / CF_PYTHON / HWAXI_PYTHON, else this one."""
    name, val = _first_env(ENV_PYTHON)
    if val:
        if not Path(val).is_file():
            raise ToolNotFound("%s=%s does not point at a file.\n%s" % (
                name, val, _howto("RGBRN_PYTHON", r"C:\Python312\python.exe", "/usr/bin/python3")))
        return val
    return sys.executable


def _holds_launcher(folder: Path) -> bool:
    return (folder / "vivado.bat").is_file() or (folder / "vivado").is_file()


def vivado_launcher_file(value) -> Optional[Path]:
    """`value` as an absolute path when it names a vivado / vivado.bat / vivado.exe file, wherever it lies; else None."""
    p = _abs(value)
    return p if p.is_file() and p.name.lower() in VIVADO_LAUNCHERS else None


def vivado_install_dir(value) -> Optional[Path]:
    """Install directory named by `value`: that directory, its bin folder or the vivado launcher inside that folder; None
    otherwise.  A launcher outside the bin folder of an installation names none (its grandparent is not one)."""
    p = _abs(value)
    if p.is_file():
        if vivado_launcher_file(p) and p.parent.name.lower() == "bin" and _holds_launcher(p.parent):
            return p.parent.parent
        return None
    if (p / "bin" / ("vivado.bat" if _IS_WIN else "vivado")).is_file() or (p / "bin" / "vivado.bat").is_file():
        return p
    if p.name.lower() == "bin" and _holds_launcher(p):
        return p.parent
    return None


def vivado_root() -> Path:
    """Vivado install directory (the one that contains bin/vivado.bat)."""
    tried = []
    for n in ENV_VIVADO:
        v = os.environ.get(n, "").strip().strip('"')
        if not v:
            continue
        root = vivado_install_dir(v)
        if root:
            if tried:
                _warn_once("not a Vivado installation: %s; using %s (%s)" % ("; ".join(tried), root, n))
            return root
        tried.append("%s=%s" % (n, v))
    which = shutil.which("vivado.bat") or shutil.which("vivado")
    if which:
        root = vivado_install_dir(Path(which).resolve())
        if root:
            if tried:
                _warn_once("not a Vivado installation: %s; using %s (vivado on PATH)" % ("; ".join(tried), root))
            return root
        tried.append("vivado on PATH=%s (not in the bin folder of an installation)" % which)
    raise ToolNotFound(
        "Vivado not found%s. Point VIVADO (or CF_VIVADO) at the install directory that contains "
        "bin/vivado.bat, or put vivado on PATH.\n%s" % (
            " (not valid: %s)" % "; ".join(tried) if tried else "",
            _howto("VIVADO", r"C:\Xilinx\Vivado\2025.2", "/opt/Xilinx/Vivado/2025.2")))


def resolve_vivado(explicit=None) -> Path:
    """Vivado install directory for a command-line value (--vivado), else vivado_root().

    The value may name the install directory, its bin folder or the vivado / vivado.bat launcher inside that folder.
    When it does not resolve, ToolNotFound is raised; no other installation is used in its place."""
    value = "" if explicit is None else str(explicit).strip().strip('"')
    if not value:
        return vivado_root()
    root = vivado_install_dir(value)
    if root is None:
        if vivado_launcher_file(value):
            raise ToolNotFound("no Vivado installation at %s: the file is not in the bin folder of an installation (the "
                               "synth, route and build-board targets and the 4_fpga scripts start such a launcher as it "
                               "is); here give the install directory that contains bin/vivado.bat" % value)
        raise ToolNotFound("no Vivado installation at %s (give the install directory that contains bin/vivado.bat, "
                           "its bin folder, or the vivado.bat / vivado inside it)" % value)
    return root


def vivado_bat(explicit=None) -> Path:
    """The vivado launcher of resolve_vivado(explicit)."""
    root = resolve_vivado(explicit)
    for name in (("vivado.bat", "vivado") if _IS_WIN else ("vivado", "vivado.bat")):
        cand = root / "bin" / name
        if cand.is_file():
            return cand
    raise ToolNotFound("no vivado launcher below %s/bin" % root)


def _matlab_exe_from(value) -> Optional[Path]:
    p = _abs(value)
    if p.is_file() and p.name.lower() in ("matlab.exe", "matlab"):
        return p
    for sub in ("bin/matlab.exe", "bin/matlab"):
        cand = p.joinpath(*sub.split("/"))
        if cand.is_file():
            return cand
    return None


def matlab_exe() -> Path:
    """matlab.exe: MATLAB / MATLAB_ROOT / RGBRN_MATLAB (install dir or exe), else PATH."""
    tried = []
    for n in ENV_MATLAB:
        v = os.environ.get(n, "").strip().strip('"')
        if not v:
            continue
        exe = _matlab_exe_from(v)
        if exe:
            if tried:
                _warn_once("not a MATLAB installation: %s; using %s (%s)" % ("; ".join(tried), exe, n))
            return exe
        tried.append("%s=%s" % (n, v))
    which = shutil.which("matlab")
    if which:
        exe = Path(os.path.abspath(which))
        if tried:
            _warn_once("not a MATLAB installation: %s; using %s (matlab on PATH)" % ("; ".join(tried), exe))
        return exe
    raise ToolNotFound(
        "MATLAB not found%s. Point MATLAB at the install directory (containing bin/matlab.exe) or "
        "put matlab on PATH; MATLAB is only needed for the dataset-generation stage.\n%s" % (
            " (not valid: %s)" % "; ".join(tried) if tried else "",
            _howto("MATLAB", r"C:\Program Files\MATLAB\R2026a", "/usr/local/MATLAB/R2026a")))


def resolve_matlab(explicit=None) -> Path:
    """MATLAB executable for a command-line value (--matlab: install directory or matlab.exe), else matlab_exe().

    A file counts only when it is named matlab.exe or matlab.  When the value does not resolve, ToolNotFound is raised;
    no other installation is used in its place."""
    value = "" if explicit is None else str(explicit).strip().strip('"')
    if not value:
        return matlab_exe()
    exe = _matlab_exe_from(value)
    if exe is None:
        raise ToolNotFound("no MATLAB at %s (give the install directory that contains bin/matlab.exe, or the path "
                           "of matlab.exe)" % value)
    return exe


def matlab_root() -> Path:
    return matlab_exe().parent.parent


def jtag_serial(required: bool = False) -> str:
    """JTAG cable serial substring from RGBRN_JTAG_SERIAL ('' = first/only cable)."""
    _n, v = _first_env(ENV_JTAG)
    if v:
        return v
    if required:
        raise ToolNotFound("RGBRN_JTAG_SERIAL is not set.\n" + _howto(
            "RGBRN_JTAG_SERIAL", "<serial shown by Vivado hw_manager>", "<serial>"))
    return ""


def workspace_root() -> Path:
    """Research-workspace directory used to expand <WS> in imported scripts (RGBRN_WS)."""
    name, v = _first_env(ENV_WS)
    if v and Path(v).is_dir():
        return Path(v)
    raise ToolNotFound("RGBRN_WS is not set to an existing directory; it is only needed by scripts that "
                       "still carry the <WS> placeholder.\n" + _howto("RGBRN_WS", "<research workspace directory>", "/data/workspace"))


# ---------------------------------------------------------------------------- placeholders
def placeholder_values() -> dict:
    """Resolvers for the placeholders written by tools/scrub_paths.py (lazy, may raise)."""
    return {
        "<WS>": lambda: workspace_root().as_posix(),
        "<PYTHON>": python_exe,
        "<PYTHON_ENV>": lambda: str(Path(python_exe()).parent),
        "<VIVADO_ROOT>": lambda: vivado_root().as_posix(),
        "<MATLAB_ROOT>": lambda: matlab_root().as_posix(),
        "<JTAG_SERIAL>": lambda: jtag_serial(),
        "<HOST>": socket.gethostname,
        "<USER>": getpass.getuser,
    }


def expand(text: str) -> str:
    """Replace the scrub placeholders in `text`; unresolvable ones raise ToolNotFound.
    <ABS> and <EMAIL> are never expandable and raise ValueError when present."""
    for bad in ("<ABS>", "<EMAIL>", "<PRIVATE>"):
        if bad in text:
            raise ValueError("%s cannot be expanded; the original value was removed on purpose" % bad)
    for key, fn in placeholder_values().items():
        if key in text:
            text = text.replace(key, fn())
    return text


# ---------------------------------------------------------------------------- command line
def _describe(vivado: Optional[str] = None, matlab: Optional[str] = None) -> list[tuple[str, str, str]]:
    rows = []

    def add(label, fn):
        try:
            rows.append((label, "OK", str(fn())))
        except ToolNotFound as exc:
            rows.append((label, "MISSING", str(exc).splitlines()[0]))
        except Exception as exc:  # noqa: BLE001 - diagnostic only
            rows.append((label, "ERROR", repr(exc)))

    add("repository root", repo_root)
    if _IS_WIN and rows and ")" in rows[-1][2]:      # Vivado 2025.2 setupEnv.bat fails below such a folder
        rows.append(("repository path", "WARNING", "contains ')': the Vivado 2025.2 launchers fail there; move the "
                                                   "repository to a path without parentheses"))
    add("python", python_exe)
    add("vivado root", lambda: resolve_vivado(vivado))
    add("vivado.bat", lambda: vivado_bat(vivado))
    add("matlab", lambda: resolve_matlab(matlab))
    add("jtag serial", lambda: jtag_serial() or "(unset: first/only cable)")
    add("workspace (<WS>)", workspace_root)
    return rows


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    for flag in ("root", "python", "vivado", "vivado-bat", "matlab", "jtag-serial"):
        ap.add_argument("--" + flag, action="store_true", help="print only this value")
    ap.add_argument("--require", nargs="*", default=[], metavar="NAME",
                    help="exit 1 if one of root/python/vivado/matlab cannot be resolved")
    ap.add_argument("--with-vivado", metavar="PATH", help="report this --vivado value instead of the variables")
    ap.add_argument("--with-matlab", metavar="PATH", help="report this --matlab value instead of the variables")
    args = ap.parse_args(argv)
    single = {"root": repo_root, "python": python_exe, "vivado": lambda: resolve_vivado(args.with_vivado),
              "vivado_bat": lambda: vivado_bat(args.with_vivado), "matlab": lambda: resolve_matlab(args.with_matlab),
              "jtag_serial": jtag_serial}
    chosen = [k for k in single if getattr(args, k)]
    try:
        if chosen:
            for k in chosen:
                print(single[k]())
            return 0
        rows = _describe(args.with_vivado, args.with_matlab)
        for label, status, value in rows:
            print("%-18s %-8s %s" % (label, status, value))
        wanted = {"root": "repository root", "python": "python", "vivado": "vivado root", "matlab": "matlab"}
        bad = [n for n in args.require if any(r[0] == wanted.get(n, n) and r[1] != "OK" for r in rows)]
        return 1 if bad else 0
    except ToolNotFound as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
