"""Locate the AArch64 bare-metal toolchain that ships with Vitis (aarch64-none-elf-gcc / objcopy / size).

Search order: $AARCH64_NONE_ELF_GCC (full path of the gcc executable), $VITIS / $XILINX_VITIS
(Vitis install directory), the Vitis directory next to $VIVADO / $CF_VIVADO / $HWAXI_VIVADO
(install directory or vivado.bat), PATH, then the Vitis directory next to the vivado on PATH.
"""
import os
import shutil
import sys
from pathlib import Path

EXE = ".exe" if os.name == "nt" else ""
HOST = "nt" if os.name == "nt" else "lin"
_REPORTED = set()


def _from_vitis(root):
    return Path(root) / "gnu" / "aarch64" / HOST / "aarch64-none" / "bin" / ("aarch64-none-elf-gcc" + EXE)


def _repo_root_module():
    """tools/repo_root.py: the Vivado lookup shared by the repository."""
    tools = next(p for p in Path(__file__).resolve().parents if (p / "tools" / "repo_root.py").is_file()) / "tools"
    if str(tools) not in sys.path:
        sys.path.append(str(tools))
    import repo_root
    return repo_root


def gcc() -> Path:
    env = os.environ.get("AARCH64_NONE_ELF_GCC")
    if env and Path(env).is_file():
        return Path(env)
    rr = _repo_root_module()
    roots = [os.environ.get(v) for v in ("VITIS", "XILINX_VITIS")]
    for v in rr.ENV_VIVADO:
        value = os.environ.get(v, "").strip().strip('"')
        if not value:
            continue
        install = rr.vivado_install_dir(value)
        if install:
            roots.append(str(install.parent / "Vitis"))
        elif v not in _REPORTED:       # reported and passed over (once: tool() calls this again)
            _REPORTED.add(v)
            print("warning: %s=%s names no Vivado installation; no Vitis is looked for next to it" % (v, value), file=sys.stderr)
    for root in roots:
        if root and _from_vitis(root).is_file():
            return _from_vitis(root)
    found = shutil.which("aarch64-none-elf-gcc")
    if found:
        return Path(found)
    try:
        root = rr.vivado_root().parent / "Vitis"
        if _from_vitis(root).is_file():
            return _from_vitis(root)
    except rr.ToolNotFound:
        pass
    raise SystemExit("aarch64-none-elf-gcc not found: set AARCH64_NONE_ELF_GCC or VITIS (Vitis install directory)")


def tool(name: str) -> Path:
    """Sibling tool of the gcc, e.g. tool('objcopy') -> aarch64-none-elf-objcopy."""
    g = gcc()
    return g.with_name("aarch64-none-elf-" + name + EXE)