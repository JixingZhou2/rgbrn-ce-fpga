#!/usr/bin/env python3
"""Bind public stimuli to local builds, then operate the reviewed PS XSDB scripts."""
import argparse
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

import pscommon as P

BRINGUP = P.HERE / "harness" / "bringup"
TCL = P.HERE / "harness" / "campaign" / "tcl"
BOARD_STATE = P.WORK / "ps_board" / "state"
STAGES = {"s1":"s1_ps_setup", "s2":"s2_psaxi", "s3":"s3_g3", "s4":"s4_smoke", "s9":"s9_status"}
PHASES = ("smoke", "per-power", "csi", "screen-v3", "screen-mixed", "main-v3", "main-mixed", "mixed-csi")
ENV = {"v3":("RGBRN_PS_V3_BIT", "RGBRN_PS_V3_SHA"), "mixed":("RGBRN_PS_MIXED_BIT", "RGBRN_PS_MIXED_SHA"),
       "psu":("RGBRN_PS_INIT", "RGBRN_PS_INIT_SHA"), "psaxi":("RGBRN_PS_AXI_BIT", "RGBRN_PS_AXI_SHA")}


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def artifact(kind):
    path_key, sha_key = ENV[kind]
    path = Path(os.environ[path_key]).resolve()
    sha = os.environ[sha_key].lower()
    require(re.fullmatch(r"[a-f0-9]{64}",sha) and path.is_file() and P.sha256_file(path)==sha,
            f"{kind} path/hash do not match ({path_key}, {sha_key})")
    return str(path),sha


def fresh_dir(path):
    P.assert_output_allowed(path)
    path.mkdir(parents=True, exist_ok=False)


def checked_member(root, name):
    p = (root / name).resolve()
    require(p.is_relative_to(root) and p.is_file(), f"missing or out-of-root asset member {name}")
    return p


def prepare(out, iq):
    require(not out.exists(), f"already exists: {out}")
    local = {kind:artifact(kind) for kind in ENV}
    require(local["v3"][1] != local["mixed"][1], "two distinct hardware builds required")
    checked = {}
    jobs = {}
    for spec in sorted((P.HERE / "jobs").glob("*.json")):
        d = P.read_json(spec)
        d["bit"], d["bitstream_sha256"] = local[d["weights"]]
        for row in d["batches"]:
            iq_member = row.pop("iq_file")
            p = checked_member(iq,iq_member)
            if p not in checked:
                checked[p] = p.stat().st_size, P.sha256_file(p)
            require(checked[p] == (row["mm2s_bytes"],row["iq_sha256"]), f"wrong IQ size or SHA-256 {iq_member}")
            row["iq_words_file"] = str(p)
            if row.get("model_records"):
                model = checked_member(P.HERE,row["model_records"])
                require(P.sha256_file(model)==row["model_records_sha256"], f"wrong RTL reference hash {model.name}")
                row["model_records"] = str(model)
        jobs[spec.name] = d
    require(len(checked)==928 and len(jobs)==10, "incomplete public IQ asset or board job set")
    fresh_dir(out)
    for filename, job in jobs.items():
        P.write_json(out / "jobs" / filename,job)
    P.write_json(out / "local_config.json",{"artifacts":local, "iq":str(iq)})
    print(f"Prepared {len(jobs)} local jobs from {len(checked)} verified IQ files in {out}")


def config(out):
    d = P.read_json(out / "local_config.json")
    env = os.environ.copy()
    for role,(path,sha) in d["artifacts"].items():
        path_key, sha_key = ENV[role]
        require(P.sha256_file(path) == sha, f"changed local {role} artifact; prepare a fresh run")
        env[path_key],env[sha_key] = path,sha
    env["PSCAMP_STATE_DIR"] = str(BOARD_STATE)
    return d,env


def xsdb(exe):
    if exe:
        p = Path(exe).resolve()
        require(p.is_file(), "XSDB executable missing")
        return str(p)
    if os.environ.get("VIVADO"):
        v = Path(os.environ["VIVADO"])
        return xsdb(v / "bin" / ("xsdb.bat" if os.name == "nt" else "xsdb"))
    found = shutil.which("xsdb.bat" if os.name == "nt" else "xsdb")
    require(found, "set VIVADO or give --xsdb")
    return found


def validate_live(env):
    require(env.get("RGBRN_JTAG_SERIAL"), "set RGBRN_JTAG_SERIAL to the cable selected for this run")
    for n in ("PL_LOCKOUT.txt", "PL_INFLIGHT.txt"):
        require(not (BOARD_STATE / n).exists(), f"{n} blocks PL access; diagnose before further commands")
    with socket.create_connection(("127.0.0.1",3121),timeout=2):
        pass
    cmd = ["tasklist", "/FO", "CSV", "/NH"] if os.name=="nt" else ["ps", "-A", "-o", "comm="]
    procs = subprocess.check_output(cmd,text=True,errors="replace")
    require(not re.search(r'(?im)^["\s]*(?:rdi_)?(?:xsct|xsdb)(?:\.exe)?(?=[",\s]|$)',procs),
            "another XSDB/XSCT process is running")


def bringup(args, out):
    local, env = config(out)
    suffix = "live" if args.live else "dry"
    dest = out / "bringup" / f"{args.stage}_{time.time_ns()}_{suffix}"
    state = BOARD_STATE if args.live else out / "dry_state"
    cmd = [xsdb(args.xsdb), str(BRINGUP / (STAGES[args.stage]+".xsdb")), "-out", str(dest), "-state-dir", str(state)]
    if args.stage=="s4":
        cmd += ["-iq",str(Path(local["iq"]) / "tgnb" / "m7_snr22_b000.bin")]
    if args.prior:
        cmd += ["-prior",args.prior]
    if args.check_only:
        cmd += ["-check-only"]
    if args.stage=="s1":
        cmd += ["-no-hb-selftest"]
    if args.live:
        validate_live(env)
        cmd += ["-live"]
    rc = subprocess.run(cmd,env=env).returncode
    log = (dest / "log.txt").read_text(encoding="utf-8",errors="replace")
    require(rc==0 and "==== PASS " in log and (not args.live or "DRY RUN" not in log), f"bring-up did not pass: {dest}")


def serve(args,out):
    _, env = config(out)
    q = out / "queue"
    require(not (q / "stop").exists(), "stopped queue; begin a new prepared run")
    cmd = [xsdb(args.xsdb), str(TCL / "ps_session.tcl"), "serve", q.as_posix(),
           (out / "session").as_posix(), "tcp:127.0.0.1:3121"]
    if not args.live:
        print(subprocess.list2cmdline(cmd))
        return
    validate_live(env)
    require(subprocess.run(cmd,env=env).returncode==0, "XSDB session failed")


def tcl_word(val):
    s = val.as_posix() if isinstance(val,Path) else str(val)
    require(not any(c in s for c in "{}\\\r\n"), f"unsupported Tcl path or argument {s!r}")
    return "{"+s+"}"


def check_main_selection(out):
    from verify_evidence import pick_screening, rows

    cooked = []
    for w in ("v3","mixed"):
        path = out / f"screen-{w}" / "campaign"
        status = P.read_json(path / "status.json")
        post = P.read_json(path.parent / "sanity_post" / "status.json")
        require(status["acceptable"] and not status["dry"] and status["batches_done"]==288 and post["status"]=="PASS",
                f"screening not accepted for {w}")
        pairs = {(r["point"],int(r["batch"])):int(r["fcs_ok"]) for r in rows(path / "board_per_batches.csv")}
        require(len(pairs)==288 and set(Counter(p for p,_ in pairs).values())=={4}, f"bad point coverage for {w}")
        cooked.append(pairs)
    got = pick_screening(*cooked)
    expected = P.read_json(P.HERE / "evidence" / "af" / "selection_vs_stage_M_plan.json")["selected_points"]
    require(got==expected,"live screening selected a different cohort. Preserve the screening run before continuing")


def phase_tcl(phase, out, local):
    job = lambda x:tcl_word(out / "jobs" / (x+".json"))
    dest = out / phase
    d = tcl_word(dest)
    sanity = job("sanity_v3")
    led = f"::psboard::led_bscan {tcl_word(dest / 'bscan')}"
    if phase=="smoke":
        return f"::psboard::adopt_bringup\n::psboard::release_check\n::camp::phase6_smoke {job('smoke_csi_v3')} {sanity} {d}"
    if phase=="per-power":
        return f"""::camp::phase7_start {d}
{led}
set before [::pspow::header retry_idle_start]
::pspow::idle 90 progress_check
set after [::pspow::header retry_idle_end]
if {{[dict get $after count]-[dict get $before count]<800 || [dict get $after errors]}} {{error {{power logger failed progress check}}}}
::camp::stop_unless [::camp::phase7_run {job('per160_v3')} {d}] {{TGn-B PER}}
set cores [::psboard::a53_states [::psboard::target_props]]
if {{!$::pspow::ACTIVE || $::pspow::SAMPLING || ![::psboard::core_running $cores 0]}} {{error {{unexpected logger state}}}}
foreach n {{1 2 3}} {{if {{![::psboard::core_halted $cores $n]}} {{error {{unexpected running peer}}}}}}
::psboard::select {{Cortex-A53 #0*}}
::pssafe::hw {{stop completed power logger}} {{stop}}
::psboard::select_psu
set ::pspow::ACTIVE 0"""
    if phase=="csi":
        return f"::camp::program_g3\n{led}\n::camp::phase8_csi {job('csi6_v3')} {sanity} {d}"
    mixed = phase.endswith("mixed") or phase=="mixed-csi"
    setup = "::camp::program_g3"
    if mixed:
        bit,sha = local["artifacts"]["mixed"]
        setup = f"::camp::approve_mixed_bitstream {tcl_word(sha)} {{locally verified routed PS mixture build}}\n::psboard::program {tcl_word(Path(bit))} {tcl_word(sha)}"
        sanity = job("sanity_mixed")
    if phase=="mixed-csi":
        return f"{setup}\n{led}\n::camp::mixed_csi {job('csi_mixed3')} {sanity} {d}"
    mode = "S" if phase.startswith("screen") else "M"
    weights = "mixed" if mixed else "v3"
    return f"{setup}\n{led}\n::camp::phase9_run {sanity} {job(f'af{mode}_{weights}')} {d}"


def enqueue(args,out):
    local,_ = config(out)
    body = phase_tcl(args.phase,out,local)
    if not args.live:
        print(body)
        return
    q = out / "queue"
    for n in ("PL_LOCKOUT.txt", "PL_INFLIGHT.txt"):
        require(not (BOARD_STATE / n).exists(), f"{n} blocks campaign")
    require(not (q / "stop").exists() and not any((q / "inbox").iterdir()) and not any((q / "running").iterdir()),
            "queue stopped or busy")
    beat = q / "heartbeat.txt"
    expected_gate = "closed" if args.phase=="smoke" else "open"
    require(time.time()-beat.stat().st_mtime < 8 and f"aborted=0 gate={expected_gate}" in beat.read_text(),
            "no idle session in the required gate state")
    require(not (out / args.phase).exists(), "select a fresh run rather than overwriting board evidence")
    if args.phase.startswith("main-"):
        check_main_selection(out)
    name = f"{time.time_ns()}_{args.phase}"
    tmp = q / "inbox" / f"{name}.tmp"
    tmp.write_text(body+"\n", encoding="utf-8", newline="\n")
    tmp.rename(tmp.with_suffix(".tcl"))
    print(f"Queued {name}; inspect {q / 'outbox' / (name+'.json')} before continuing")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out",type=Path,default=P.WORK / "ps_board" / "replay")
    sub = parser.add_subparsers(dest="command",required=True)
    make = sub.add_parser("prepare",help="verify local builds and replay asset; prepare jobs without connecting to the board")
    make.add_argument("--iq",type=Path,default=P.WORK / "ps_iq")
    bring = sub.add_parser("bringup")
    bring.add_argument("stage",choices=STAGES)
    bring.add_argument("--prior",choices=("none","psfree","psaxi","g3"))
    bring.add_argument("--check-only",action="store_true")
    session = sub.add_parser("serve")
    queued = sub.add_parser("enqueue")
    queued.add_argument("phase",choices=PHASES)
    for p in (bring,session):
        p.add_argument("--xsdb",type=Path)
    for p in (bring,session,queued):
        p.add_argument("--live",action="store_true")
    args = parser.parse_args(argv)
    try:
        out = args.out.resolve()
        P.assert_output_allowed(out)
        if args.command=="prepare":
            prepare(out,args.iq.resolve())
        else:
            {"bringup":bringup,"serve":serve,"enqueue":enqueue}[args.command](args,out)
    except (ValueError,OSError,KeyError,subprocess.SubprocessError) as e:
        print(f"STOP: {e}",file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
