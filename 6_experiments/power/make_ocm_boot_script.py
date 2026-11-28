#!/usr/bin/env python3
"""Generate the xsdb boot script that starts the System Controller app through the OCM.

Input : <repo>/work/power/ps_app/build_ocm/app_ocm.bin (built with ps_app/build_ocm.py, AArch64 bare-metal toolchain)
Output: an xsdb script (default <repo>/work/power/sc_ocm_boot.xsdb) that
          1. halts Cortex-A53 #0 over the JTAG DAP,
          2. forces the PS I2C0 clock/pin mux through three physical-address writes
             (CRL_APB 0xFF18003x / IOU_SLCR 0xFF5E0120),
          3. writes the app image (32-bit words) into the OCM at 0xFFFC0000,
          4. resets the core with `rst -processor -stop -clear-registers` (reset vector -> OCM) and lets it run,
          5. reads the app log header at 0x01000000 and writes BOOT_OK.txt.
No psu_init is needed in this path (the app runs from OCM with the MMU off, so every later JTAG
access uses physical addresses).  The recorded boot script of the measurement is the tracked
sc_ocm_boot2.xsdb (it embeds the exact image that was run); this generator regenerates the same
kind of script from a freshly built image (byte-identical output requires the same toolchain).

Usage:  python make_ocm_boot_script.py [--bin FILE] [--out FILE]
Run the result with:  xsdb sc_ocm_boot.xsdb   (board powered, JTAG connected, hw_server on localhost:3121)
"""
import argparse
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _find_repo():
    for parent in HERE.parents:
        if (parent / "tools" / "repo_root.py").is_file():
            return parent
    return HERE.parents[1]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bin", type=Path, default=_find_repo() / "work" / "power" / "ps_app" / "build_ocm" / "app_ocm.bin")
    ap.add_argument("--out", type=Path, default=_find_repo() / "work" / "power" / "sc_ocm_boot.xsdb")
    args = ap.parse_args(argv)
    raw = args.bin.read_bytes()
    raw += b"\x00" * ((-len(raw)) % 4)
    words = list(struct.unpack("<%dI" % (len(raw) // 4), raw))
    lines = []
    lines.append("# Auto-generated: boot System Controller app via PA/OCM + A53 processor reset")
    lines.append("# BOOT_OK file: $SC_BOOT_OK or ./BOOT_OK.txt (written when the app log header is readable)")
    lines.append('set OKFILE [expr {[info exists ::env(SC_BOOT_OK)] ? $::env(SC_BOOT_OK) : "BOOT_OK.txt"}]')
    lines.append("proc logmsg {m} { puts \"\\[[clock format [clock seconds] -format %H:%M:%S]\\] $m\"; flush stdout }")
    lines.append("connect")
    lines.append("targets -set -filter {name =~ \"Cortex-A53 #0\"}")
    lines.append("catch {stop}")
    lines.append('logmsg "core0 halted"')
    lines.append("catch {mwr -address-space PA 0xFF180038 0x00000040}")
    lines.append("catch {mwr -address-space PA 0xFF18003C 0x00000040}")
    lines.append("catch {mwr -address-space PA 0xFF5E0120 0x01010F00}")
    lines.append('logmsg "I2C0 clock/pin mux forced"')
    for i in range(0, len(words), 128):
        chunk = words[i:i + 128]
        lines.append("mwr -address-space PA 0x%08X %s" % (0xFFFC0000 + 4 * i, "{" + " ".join("0x%08X" % w for w in chunk) + "}"))
    lines.append('set w0 [lindex [mrd -address-space PA -value 0xFFFC0000 2] 0]')
    lines.append('logmsg [format "OCM first word = 0x%08x" $w0]')
    lines.append("if {[catch {rst -processor -stop -clear-registers} e]} { logmsg \"FATAL: rst: $e\"; exit 3 }")
    lines.append("after 100")
    lines.append('set p "[catch {rrd pc} pcs] $pcs"')
    lines.append('logmsg "PC after reset: $p"')
    lines.append("if {[catch {con} e]} { logmsg \"FATAL: con: $e\"; exit 5 }")
    lines.append('logmsg "con issued"')
    lines.append("after 900")
    lines.append("catch {stop}")
    lines.append("if {[catch {set hdr [mrd -address-space PA -value 0x01000000 8]} e]} { logmsg \"FATAL: hdr: $e\"; exit 6 }")
    lines.append('logmsg "log header: $hdr"')
    lines.append("set fh [open $OKFILE w]")
    lines.append('puts $fh "hdr=$hdr"')
    lines.append("close $fh")
    lines.append("catch {con}")
    lines.append('logmsg "OCM-BOOT-OK"')
    lines.append("exit 0")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("wrote", args.out, "words:", len(words), "size:", args.out.stat().st_size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())