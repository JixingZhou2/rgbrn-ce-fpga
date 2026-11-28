#!/usr/bin/env python3
"""Build the System Controller app linked into OCM (0xFFFC0000), the image of the measurement of record.

Output: <repo>/work/power/ps_app/build_ocm/app_ocm.elf and app_ocm.bin (git-ignored).  Feed the .bin to
../make_ocm_boot_script.py (its default input) to obtain the xsdb boot script.  Needs the Vitis AArch64
toolchain (toolchain.py).
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import toolchain  # noqa: E402

GCC = toolchain.gcc()
OBJCOPY = toolchain.tool("objcopy")
SRC = HERE / "src"
HAL = SRC / "hal"
IICPS = SRC / "iicps"
REPO = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file())
BUILD = REPO / "work" / "power" / "ps_app" / "build_ocm"      # not in the tracked tree (verify would list it)
BUILD.mkdir(parents=True, exist_ok=True)
sources = [SRC / "startup.S", SRC / "main.c",
           IICPS / "xiicps.c", IICPS / "xiicps_hw.c", IICPS / "xiicps_master.c",
           IICPS / "xiicps_options.c", IICPS / "xiicps_xfer.c", HAL / "hal.c"]
cmd = [str(GCC), "-mcpu=cortex-a53", "-ffreestanding", "-nostdlib", "-nostartfiles",
       "-O2", "-g", "-Wall", "-Wextra", "-Wno-unused-parameter",
       "-I", str(HAL), "-I", str(IICPS), "-T", str(SRC / "linker_ocm.ld"),
       "-Wl,-Map=" + str(BUILD / "app_ocm.map"), "-Wl,--build-id=none",
       "-o", str(BUILD / "app_ocm.elf")] + [str(p) for p in sources]
res = subprocess.run(cmd, capture_output=True, text=True)
print(res.stdout)
print(res.stderr)
if res.returncode != 0:
    sys.exit(res.returncode)
res2 = subprocess.run([str(OBJCOPY), "-O", "binary", str(BUILD / "app_ocm.elf"), str(BUILD / "app_ocm.bin")],
                      capture_output=True, text=True)
print(res2.stdout, res2.stderr)
if res2.returncode != 0:
    sys.exit(res2.returncode)
print("OK", BUILD / "app_ocm.elf", (BUILD / "app_ocm.elf").stat().st_size, "bin", (BUILD / "app_ocm.bin").stat().st_size)