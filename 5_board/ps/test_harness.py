#!/usr/bin/env python3
"""Board-free checks for the portable PS board CLI and Tcl phase commands."""
import contextlib
import io
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pscommon as P
import run_board as R


def run_checks(tkinter):
    with tempfile.TemporaryDirectory(prefix="rgbrn_ps_check_") as tmp:
        out = Path(tmp)
        local = {"artifacts":{"mixed":[str(out / "local mixed.bit"),"a"*64]},"iq":str(out / "IQ folder")}
        t = tkinter.Tcl()
        for c in ("connect", "mrd", "mwr", "fpga", "jtag", "targets"):
            t.eval(f"proc {c} args {{error {{hardware command in an offline test}}}}")
        t.call("source",(R.TCL / "ps_session.tcl").as_posix())
        t.eval("::pssafe::set_dry 1; ::pssafe::sim_reset")
        assert t.eval("::pssafe::check r 0xA001003C 1") == ""
        assert "whitelist" in t.eval("::pssafe::check r 0xA0100000 1")
        t.eval("::psboard::connect tcp:127.0.0.1:3121; ::psboard::select_psu; ::psboard::check_ps")

        # Probe every generated queue command with Tcl's real parser and no board callbacks.
        stubs = tkinter.Tcl()
        stubs.eval("""
        namespace eval ::pssafe {proc hw args {return {}}}
        namespace eval ::psboard {
            foreach n {adopt_bringup release_check led_bscan select select_psu program} {proc $n args {return {}}}
            proc a53_states args {return {}}
            proc target_props {} {return {}}
            proc core_running args {return 1}
            proc core_halted args {return 1}
        }
        namespace eval ::camp {
            foreach n {phase6_smoke phase7_start phase7_run phase8_csi phase9_run mixed_csi stop_unless
                       approve_mixed_bitstream program_g3} {proc $n args {return {}}}
        }
        namespace eval ::pspow {
            variable ACTIVE 1
            variable SAMPLING 0
            variable calls 0
            proc header args {variable calls; incr calls; return [dict create count [expr {$calls*1100}] errors 0]}
            proc idle args {return {}}
        }
        """)
        for phase in R.PHASES:
            stubs.eval(R.phase_tcl(phase,out,local))

        with patch.object(R,"config",return_value=(local,{"RGBRN_JTAG_SERIAL":"TEST-ONLY"})), \
                patch.object(R,"xsdb",return_value="fake-xsdb"), \
                patch.object(R,"validate_live") as guard:
            invocations = []

            def fake_runner(cmd, env):
                invocations.append(cmd)
                if "-out" in cmd:
                    p = Path(cmd[cmd.index("-out")+1]); p.mkdir(parents=True)
                    p.joinpath("log.txt").write_text("==== PASS fixture\n",encoding="utf-8")
                return SimpleNamespace(returncode=0)

            with patch.object(R.subprocess,"run",side_effect=fake_runner):
                dry = SimpleNamespace(live=False, xsdb=None, stage="s4", prior="g3", check_only=False)
                R.bringup(dry,out)
                assert "-live" not in invocations[-1] and "-iq" in invocations[-1] and not guard.called
                live = SimpleNamespace(**{**vars(dry),"live":True})
                R.bringup(live,out)
                assert "-live" in invocations[-1] and guard.call_count==1
                with contextlib.redirect_stdout(io.StringIO()):
                    R.serve(dry,out)
                    R.enqueue(SimpleNamespace(live=False,phase="main-mixed"),out)
                assert len(invocations)==2 and not (out / "queue").exists()
                R.serve(live,out)
                assert "serve" in invocations[-1] and guard.call_count==2


def main():
    try:
        import tkinter
    except ImportError:
        print("SKIP: Python Tcl/Tk unavailable")
        return 77
    run_checks(tkinter)
    print("PS HARNESS PASS: Tcl safety and 8 phase plans, dry/live launcher dispatch under a no-hardware mock")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
