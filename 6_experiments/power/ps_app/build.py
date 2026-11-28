#!/usr/bin/env python3
"""Build the ZCU102 System Controller (PS) power-logger bare-metal app, DDR-linked (build/app.elf).

This is the variant that was first tried (loaded to DDR after psu_init); the measurement of
record uses the OCM-linked build (build_ocm.py).  Needs the Vitis AArch64 toolchain (toolchain.py).
Output goes to <repo>/work/power/ps_app/build/ (git-ignored; ELF/BIN files are never tracked).
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import toolchain  # noqa: E402

GCC = toolchain.gcc()
SRC = HERE / "src"
HAL = SRC / "hal"
IICPS = SRC / "iicps"
REPO = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file())
BUILD = REPO / "work" / "power" / "ps_app" / "build"          # not in the tracked tree (verify would list it)
BUILD.mkdir(parents=True, exist_ok=True)

sources = [SRC / "startup.S", SRC / "main.c",
           IICPS / "xiicps.c", IICPS / "xiicps_hw.c", IICPS / "xiicps_master.c",
           IICPS / "xiicps_options.c", IICPS / "xiicps_xfer.c", HAL / "hal.c"]
cmd = [str(GCC), "-mcpu=cortex-a53", "-ffreestanding", "-nostdlib", "-nostartfiles",
       "-O2", "-g", "-Wall", "-Wextra", "-Wno-unused-parameter",
       "-I", str(HAL), "-I", str(IICPS),
       "-T", str(SRC / "linker.ld"),
       "-Wl,-Map=" + str(BUILD / "app.map"), "-Wl,--build-id=none",
       "-o", str(BUILD / "app.elf")] + [str(p) for p in sources]
print(" ".join(cmd))
res = subprocess.run(cmd, capture_output=True, text=True)
print(res.stdout)
print(res.stderr)
if res.returncode != 0:
    sys.exit(res.returncode)
size = subprocess.run([str(toolchain.tool("size")), str(BUILD / "app.elf")], capture_output=True, text=True)
print(size.stdout, size.stderr)
print("OK", BUILD / "app.elf", (BUILD / "app.elf").stat().st_size, "bytes")