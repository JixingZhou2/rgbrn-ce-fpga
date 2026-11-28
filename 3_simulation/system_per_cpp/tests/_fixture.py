"""Shared fixture of the dry-run tests: a throw-away copy of cesim_min plus a fake Vivado directory.

Nothing here starts Vivado or XSim.  The fake Vivado directory only carries the four stock files
the backend reads (settings64.bat, data/xsim/xsim.ini, data/verilog/src/glbl.v, data/rsb/busdef) and the
Vivado-generated files that are not shipped (IP simulation wrappers, Viterbi netlist) are replaced by
one-line placeholders, so `prepare_backend` can run through its complete file handling.
"""
from __future__ import annotations

import contextlib
import shutil
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]          # 3_simulation/system_per_cpp
for _p in (str(ROOT), str(ROOT / "scripts"), str(ROOT / "cesim_min" / "tools")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import check_tree  # noqa: E402
from scripts import system_error_rate_backend as backend  # noqa: E402

PLACEHOLDER = "// placeholder for a Vivado-generated file (dry-run test only)\n"


class Environment:
    def __init__(self, tmp: Path, tree: Path, vivado: Path):
        self.tmp, self.tree, self.vivado = tmp, tree, vivado


def make_fake_vivado(base: Path) -> Path:
    vivado = base / "Vivado"
    (vivado / "bin").mkdir(parents=True)
    (vivado / "settings64.bat").write_text("@echo off\n", encoding="ascii")
    (vivado / "data" / "xsim").mkdir(parents=True)
    (vivado / "data" / "xsim" / "xsim.ini").write_text("std=$RDI_DATADIR/xsim/vhdl/std\n", encoding="ascii")
    (vivado / "data" / "verilog" / "src").mkdir(parents=True)
    (vivado / "data" / "verilog" / "src" / "glbl.v").write_text("module glbl ();\nendmodule\n", encoding="ascii")
    (vivado / "data" / "rsb" / "busdef").mkdir(parents=True)
    (vivado / "data" / "rsb" / "busdef" / "README.txt").write_text("stub\n", encoding="ascii")
    return vivado


@contextlib.contextmanager
def dry_environment(with_generated: bool = True):
    """Yield an Environment whose tree is a copy of cesim_min (optionally with placeholders)."""
    with tempfile.TemporaryDirectory(prefix="cesim_dry_") as raw:
        tmp = Path(raw).resolve()
        try:
            str(tmp).encode("ascii")
        except UnicodeEncodeError:
            raise unittest_skip("the temporary directory path is not ASCII (the backend requires ASCII paths)")
        tree = tmp / "cesim_min"
        shutil.copytree(backend.TREE, tree, ignore=shutil.ignore_patterns("__pycache__", "tools"))
        vivado = make_fake_vivado(tmp)
        if with_generated:
            for rel in check_tree.analyse(tree)["generated"]:
                target = tree / rel
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(PLACEHOLDER, encoding="ascii")
            funcsim = tree / "viterbi_v7_0_funcsim.v"
            funcsim.write_text("module viterbi_v7_0 ();\nendmodule\n", encoding="ascii")
        else:       # a tree that prepare_cesim_min.py completed holds the generated files: the copy starts without them
            for rel in check_tree.analyse(tree)["generated"] + ["viterbi_v7_0_funcsim.v"]:
                (tree / rel).unlink(missing_ok=True)
        patches = mock.patch.multiple(
            backend, TREE=tree, RTL=tree / "ip/openofdm_rx/verilog", TEMPLATE=tree / "sim_template",
            VITERBI_FUNCSIM=tree / "viterbi_v7_0_funcsim.v", DEFAULT_WEIGHTS=tree / "ce_dpi/ce_core_weights_s16mr_pc.h")
        with patches:
            yield Environment(tmp, tree, vivado)


def unittest_skip(message):
    import unittest
    return unittest.SkipTest(message)
