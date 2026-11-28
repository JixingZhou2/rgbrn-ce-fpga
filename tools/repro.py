#!/usr/bin/env python3
"""One command line for every reproduction step of the repository.

    python -B tools/repro.py list                    # all targets, what they run, what they need
    python -B tools/repro.py <target> [options] [-- extra args for the last command]

``run.ps1`` (PowerShell) and the ``Makefile`` are thin wrappers around this file; every command shown here is
the documented command of the component that owns it (see the READMEs of ``1_dataset_generation`` ... ``7_paper_results``).

How a target runs
-----------------
A target is a list of steps.  A step either needs nothing but Python (it is *executed*), or it needs Vivado, a
board, a long campaign or another licensed tool (it is *gated*: the exact command is printed, and it is executed
only with ``--run``).  The ``data`` and ``train`` targets are the exception: their steps are not gated, so asking
for them starts MATLAB or the training (CUDA by default) at once.  ``--print`` prints every step and executes
nothing.  ``--dry`` switches the underlying tools to their own plan / prepare-only mode where they have one (no
hardware is touched in that mode).  A dry run installs nothing, starts no training and no MATLAB, and neither
downloads assets nor rewrites tracked files: where a tool has no plan mode (``setup``, ``manifest``,
``assets --mode download | extract``, ``tables --write``, ``data``, ``eval``, ``cpp``, the TGn-B ``train``, the
smoke training, the ``--run`` steps of ``exp-ablation`` and ``exp-af-per``) the command is only printed.

Tools: ``--vivado`` / ``--matlab``, else the variables VIVADO, CF_VIVADO, HWAXI_VIVADO / MATLAB, else PATH
(tools/repo_root.py); a command-line value that does not resolve is an error.  A ``--vivado`` file outside the bin
folder of an installation (a wrapper script) is accepted only by ``synth``, ``route`` and ``build-board``, which
start it as it is; the other targets need the install directory.  Relative ``--vivado``, ``--matlab``,
``--bitstream``, ``--local`` and ``--compiler`` paths that exist are taken from the calling directory; ``--out``
is relative to the repository root.  PowerShell steps receive this interpreter in RGBRN_PYTHON and CF_PYTHON when
those are unset.

Nothing here starts Vivado, MATLAB, a training run or the board unless you ask for the matching target.  Every
generator of the repository refuses an existing output directory; products go to ``work/`` (git-ignored).

Exit code: 0 when every executed step succeeded; the exit code of the first failing step otherwise; 2 on usage errors.
Python 3.9+, standard library only (the steps use the packages of ``requirements.txt``).
"""
from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

try:  # repo_root resolves tools from environment variables; fall back to the running interpreter
    import repo_root as _rr
except Exception:  # pragma: no cover - the file ships with the repository
    _rr = None

IS_WIN = os.name == "nt"
WS = "work"  # run products of this script

PY_ERROR = ""  # set when RGBRN_PYTHON / CF_PYTHON / HWAXI_PYTHON name no file; only env, list and --print go on then


def python_exe() -> str:
    """Interpreter of the child steps (tools/repo_root.py).  A variable that names no file is reported, never used."""
    global PY_ERROR
    if _rr is None:
        return sys.executable
    try:
        return _rr.python_exe()
    except _rr.ToolNotFound as exc:
        PY_ERROR = str(exc)
        return sys.executable


PY = python_exe()


def _powershell() -> list[str]:
    for name in ("powershell", "pwsh"):
        for d in os.environ.get("PATH", "").split(os.pathsep):
            if d and any((Path(d) / (name + ext)).is_file() for ext in ((".exe", "") if IS_WIN else ("",))):
                return [name, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]


@dataclass
class Step:
    argv: Optional[list]            # None = a note only (nothing to execute)
    note: str = ""
    gated: bool = False             # execute only with --run (Vivado, board, long campaign, other licensed tool)
    needs: tuple = ()               # repository-relative files that must exist before the step runs
    hint: str = ""                  # what to do when a needed file is missing
    env: dict = field(default_factory=dict)
    ok_codes: tuple = (0,)
    cost: str = ""
    plan_only: bool = False         # a dry run of a step without a plan mode: printed, never executed


def py(script: str, *args: str, **kw) -> Step:
    return Step([PY, "-B", script, *args], **kw)


def ps1(script: str, *args: str, **kw) -> Step:
    env = dict(kw.pop("env", None) or {})
    for name in ("RGBRN_PYTHON", "CF_PYTHON"):   # else the script would take the first `python` on PATH
        if not os.environ.get(name, "").strip():
            env.setdefault(name, PY)
    return Step([*_powershell(), script, *args], env=env, **kw)


def note(text: str) -> Step:
    return Step(None, note=text)


# --------------------------------------------------------------------------------------------------------------
# targets
# --------------------------------------------------------------------------------------------------------------

TARGETS: dict[str, dict] = {}


def target(name: str, doc: str, needs: str = "Python", cost: str = ""):
    def deco(fn: Callable):
        TARGETS[name] = {"fn": fn, "doc": doc, "needs": needs, "cost": cost}
        return fn
    return deco


CKPT = "2_training/checkpoints/paper_model/model.pt"
TEST_NPZ = "work/data/test/dataset.npz"


def _asset(ids: str) -> str:
    """Hint for a missing release asset: the archives are not part of the repository and are fetched or copied first."""
    return ("download %s from the release page, or run: python -B tools/repro.py assets --only %s --mode download\n"
            "       then: python -B tools/repro.py assets --only %s --mode extract   (add --local <folder of the .zip> "
            "for an archive saved elsewhere)" % (", ".join(i + ".zip" for i in ids.split(",")), ids, ids))


ASSET_HINT = _asset("data_tgnb_v3") + "\n       (or generate the data: python -B tools/repro.py data)"


def _from_cli(a, option: str, value: str, resolve) -> str:
    """A tool path given on the command line, resolved.  One that does not resolve ends the run (--print: a warning)."""
    try:
        return str(resolve(value))
    except _rr.ToolNotFound as exc:
        if not a.print_only:
            raise SystemExit("%s: %s" % (option, exc))
        print("warning: %s: %s" % (option, str(exc).splitlines()[0]))
        return value


def _matlab(a) -> list:
    """--matlab for a MATLAB step: the executable that an install directory or a path stands for."""
    if not a.matlab or _rr is None:
        return ["--matlab", a.matlab] if a.matlab else []
    return ["--matlab", _from_cli(a, "--matlab", a.matlab, _rr.resolve_matlab)]


def _path_value(value: str) -> str:
    """A path option made absolute (the steps run in the repository root); a value that names nothing stays as typed."""
    return os.path.abspath(value) if os.path.exists(value) else value


def _compiler(a) -> list:
    """--compiler for a step: a file named from the calling directory made absolute, a command name left as typed."""
    if not a.compiler:
        return []
    return ["--compiler", os.path.abspath(a.compiler) if os.path.isfile(a.compiler) else a.compiler]


@target("setup", "install the Python requirements (pip install -r requirements.txt)", "Python + network", "minutes")
def t_setup(a):
    return [Step([PY, "-m", "pip", "install", "-r", "requirements.txt"], plan_only=a.dry)]


@target("env", "print which Python / Vivado / MATLAB / JTAG settings resolve on this machine", "Python", "seconds")
def t_env(a):
    argv = []
    if a.vivado:
        argv += ["--with-vivado", _path_value(a.vivado)]
    if a.matlab:
        argv += ["--with-matlab", _path_value(a.matlab)]
    return [py("tools/repo_root.py", *argv)]


@target("verify", "check MANIFEST.sha256 (hashes, no unlisted files, size limit, forbidden file types)", "Python", "seconds")
def t_verify(a):
    return [py("verify_manifest.py", "--strict")]


@target("manifest", "rewrite MANIFEST.sha256 (maintainers only, after editing tracked files)", "Python", "seconds")
def t_manifest(a):
    return [py("verify_manifest.py", "--write", plan_only=a.dry)]


@target("assets", "list / verify / download / extract the release assets (release/assets.json)", "Python (+ network for download)", "seconds-minutes")
def t_assets(a):
    mode = {"list": "--list", "verify": "--verify", "download": "--download", "extract": "--extract"}[a.mode]
    argv = ["tools/fetch_assets.py", mode]
    if a.only:
        argv += ["--only", a.only]
    if a.local:
        argv += ["--local", _path_value(a.local)]
    return [py(*argv, plan_only=a.dry and a.mode in ("download", "extract"))]


@target("check", "static + board-free checks of the repository (tools/check_repo.py; --full adds the test suites)", "Python", "seconds / minutes with --full")
def t_check(a):
    argv = ["tools/check_repo.py"]
    if a.full:
        argv.append("--full")
    if a.dry:
        argv.append("--no-train")      # leaves out the CPU smoke training of --full
    return [py(*argv)]


@target("tests", "board-free unit tests and self tests of every component", "Python", "seconds-minutes")
def t_tests(a):
    return [
        py("tools/test_scrub_paths.py"),
        Step([PY, "-B", "-m", "unittest", "discover", "-s", "3_simulation/tests"]),
        Step([PY, "-B", "-m", "unittest", "discover", "-s", "3_simulation/system_per_cpp/tests"]),
        Step([PY, "-B", "-m", "unittest", "discover", "-s", "4_fpga/tests"]),
        py("5_board/ps/test_harness.py", ok_codes=(0, 77)),
        py("5_board/harness/self_test.py"),
        py("5_board/harness/tcl_check.py", ok_codes=(0, 77)),     # 77: skipped, no tkinter / Tcl in this Python
        py("5_board/golden/compare_records.py", "--self-test"),
        py("5_board/ce_coverage/run_ce_checks.py", "--out-dir", WS + "/ce_checks"),
    ]


@target("smoke", "CPU training smoke test (artificial data, about 10-45 s); also the quickest install check", "Python + PyTorch", "seconds")
def t_smoke(a):
    return [py("2_training/run_smoke.py", "--out", a.out or WS + "/smoke_train", plan_only=a.dry)]


@target("data", "regenerate datasets: --profile tgn-b | tgn-af | system-iq, --scale smoke | full", "MATLAB R2026a + WLAN Toolbox (waveforms, banks); Python (datasets)", "tgn-b full ~5 min, tgn-af ~8 min")
def t_data(a):
    prof = a.profile or "tgn-b"
    sm = a.scale == "smoke"
    m = _matlab(a)
    steps: list = []
    if prof == "tgn-b":
        base = WS + ("/smoke" if sm else "")
        wf, bank, data = (base + "/waveforms", base + "/bank", base + "/data") if sm else \
            (WS + "/training_waveforms", WS + "/channel_bank", WS + "/data")
        steps.append(py("1_dataset_generation/run_generate_waveforms.py", "--out", wf, "--request",
                        "1_dataset_generation/data_generation/training_waveforms.json", "--seed", "20261009", *m,
                        cost="MATLAB, 35 s at paper scale"))
        steps.append(py("1_dataset_generation/run_generate_channel_bank.py", "--out", bank,
                        "--counts", *(["90", "90", "90"] if sm else ["162000", "20736", "41472"]),
                        "--seed-starts", "310000001", "320000001", "330000001",
                        "--chunk-size", "64" if sm else "8192", *m, cost="MATLAB, 3 min at paper scale"))
        steps.append(py("1_dataset_generation/run_generate_dataset.py", "--waveform-manifest", wf + "/manifest.json",
                        "--channel-bank", bank + "/manifest.json", "--out", data, "--split", "all",
                        "--counts", *(["6", "6", "6"] if sm else ["54000", "6912", "13824"]),
                        "--seed", "20261009", "--snrs", *(["20", "30"] if sm else ["0", "5", "10", "15", "20", "25", "30", "35", "40"]),
                        "--batch-size", "128", cost="CPU, 75 s at paper scale"))
        if not sm:      # smoke data are miniature and match no digest of the paper run
            steps.append(note("check against the paper run: python -B 1_dataset_generation/dataset_tools.py digest %s "
                              "and compare with 1_dataset_generation/reference_hashes.json (array_digest)"
                              % " ".join("%s/%s/dataset.npz" % (data, split) for split in ("train", "val", "test"))))
    elif prof == "tgn-af":
        base = WS + "/smoke_af" if sm else WS + "/tgn_af"
        wf = WS + "/smoke_af/waveforms" if sm else WS + "/training_waveforms"
        waveforms = py("1_dataset_generation/run_generate_waveforms.py", "--out", wf, "--request",
                       "1_dataset_generation/data_generation/training_waveforms.json", "--seed", "20261009", *m)
        manifest = ROOT / WS / "training_waveforms" / "manifest.json"
        if sm or not manifest.is_file():
            steps.append(waveforms)
        else:   # the paper-scale waveforms exist (made by the TGn-B 'data'); a failed MATLAB run writes a manifest too
            try:
                status = json.loads(manifest.read_text(encoding="utf-8-sig")).get("status")
            except (OSError, ValueError, AttributeError):
                status = "unreadable"
            if status != "completed":
                message = ("data: %s/training_waveforms/manifest.json has status %r, not 'completed' (a waveform generation "
                           "that did not finish): remove %s/training_waveforms and run the command again" % (WS, status, WS))
                if not a.print_only:
                    raise SystemExit(message)
                print("warning: " + message)
                steps.append(waveforms)
        models = ["A", "F"] if sm else ["A", "B", "C", "D", "E", "F"]
        for k in models:
            extra = ["--counts", "90", "90", "90", "--seed-starts", "610000001", "620000001", "630000001", "--chunk-size", "64"] if sm else []
            steps.append(py("1_dataset_generation/tgn_af/bank/gen_multiprofile_bank.py", "--out", f"{base}/banks/TGn-{k}",
                            "--model", f"TGn-{k}", *extra, *m, cost="MATLAB, 35-70 s per profile"))
        dsargs = ["--models", "A", "F", "--counts", "9", "9", "9"] if sm else ["--counts", "9000", "1152", "2304"]
        steps.append(py("1_dataset_generation/tgn_af/data/gen_multiprofile_dataset.py", "--waveform-manifest", wf + "/manifest.json",
                        "--bank-root", base + "/banks", "--out", base + ("/data" if sm else "/data/per_profile"), *dsargs,
                        cost="CPU, 90 s at paper scale"))
        if not sm:
            steps.append(py("1_dataset_generation/tgn_af/data/build_combined_datasets.py", "--per-profile-root",
                            base + "/data/per_profile", "--out", base + "/data/mixed", cost="CPU, 30 s"))
    elif prof == "system-iq":
        if sm:
            message = ("data: --profile system-iq has no smoke scale (the three libraries are always generated in full); "
                       "leave out --scale smoke")
            if not a.print_only:
                raise SystemExit(message)
            return [note(message)]
        for script, out in (("prepare_tgnb_system_assets.py", "system_tgnb300_assets"),
                            ("prepare_tgnb_mcs3_system_assets.py", "system_tgnb_mcs3_200_assets"),
                            ("prepare_tgnb_mcs3_dense_assets.py", "system_tgnb_mcs3_dense_assets")):
            dense = script == "prepare_tgnb_mcs3_dense_assets.py"     # reuses the MCS3 waveforms: no MATLAB, no --matlab
            steps.append(py("1_dataset_generation/system_iq/" + script, "--out", WS + "/" + out, *([] if dense else m),
                            cost="Python, minutes" if dense else "MATLAB, minutes"))
        steps.append(note("the three libraries feed the C++ PER campaigns and the 160-batch board cohort; "
                          "5_board/per_campaign/make_cases.py selects the batches (1_dataset_generation/system_iq/README.md)"))
    else:
        raise SystemExit("data: unknown --profile %r (tgn-b, tgn-af, system-iq)" % prof)
    if a.dry:
        for st in steps:
            st.plan_only = st.argv is not None
        steps.insert(0, note("dry run: the data generators have no plan mode; the commands are printed, nothing is started"))
    return steps


@target("train", "fine-tune RG-BRN: default = TGn-B paper recipe, --profile tgn-af = both A-F arms, --smoke = CPU plumbing test",
        "Python + PyTorch (+ CUDA GPU for the recorded recipe), datasets from 'data' or the assets", "TGn-B 21 min on a Quadro RTX 8000")
def t_train(a):
    if a.smoke or a.scale == "smoke":
        return t_smoke(a)
    if (a.profile or "tgn-b") == "tgn-af":
        argv = ["2_training/tgn_af/run_training.py", "--device", a.device]
        if a.dry:       # the trainer's plan mode prints the two commands and reads no dataset
            return [py(*argv, "--dry-run")]
        return [py(*argv, needs=("work/data/train/dataset.npz", "work/tgn_af/data/mixed/train/dataset.npz"),
                   hint="generate them (python -B tools/repro.py data, and python -B tools/repro.py data --profile tgn-af), or\n"
                        "       " + _asset("data_tgnb_v3,tgn_af_data_mixed"))]
    return [py("2_training/run_train.py", "--train", "work/data/train/dataset.npz", "--val", "work/data/val/dataset.npz",
               "--pretrained", "2_training/checkpoints/warm_start/model.pt", "--out", a.out or WS + "/rgbrn_finetuned",
               "--epochs", "40", "--batch-size", "128", "--lr", "0.00005", "--seed", "11", "--device", a.device,
               "--threads", "2", "--eq-weight", "0.1", "--stable-weight", "0.05", "--eq-tau", "0.05",
               "--high-snr-db", "25", "--residual-factor", "2",
               needs=("work/data/train/dataset.npz", "work/data/val/dataset.npz"), hint=ASSET_HINT, plan_only=a.dry)]


@target("eval", "evaluate: TGn-B NMSE of the shipped checkpoint + baseline acceptance (default) or the TGn A-F analyses (--profile tgn-af)",
        "Python + PyTorch; TGn-B test set (asset data_tgnb_v3); the A-F analyses need only tracked files", "TGn-B ~1-3 min, A-F seconds")
def t_eval(a):
    steps = _eval_steps(a)
    if a.dry:       # the evaluation scripts have no plan mode, and a real run would find their output folders and refuse
        for st in steps:
            st.plan_only = st.argv is not None
    return steps


def _eval_steps(a) -> list:
    if (a.profile or "tgn-b") == "tgn-af":
        runs = "6_experiments/tgn_af/eval/af_test"
        pmap = "6_experiments/tgn_af/scripts/eval/profile_map_tgn_af.json"
        methods = ["ls", "RG-BRN-TGnB", "RG-BRN-Bonly", "RG-BRN-MixedAF"]
        steps = [py("6_experiments/tgn_af/scripts/verify_campaign.py", "--summaries-only", "--out", WS + "/tgn_af_evidence.json")]
        if a.full:
            # --full evaluates new weights.  The two analyses of the recorded results are left out: they refuse existing
            # output folders, so after a plain run of this target they would stop the chain before the evaluator.
            steps.append(py("6_experiments/tgn_af/scripts/eval/run_eval_campaign.py", "--out", WS + "/tgn_af_eval", "--device", a.device,
                            gated=True, needs=("work/tgn_af/data/mixed/test/dataset.npz",),
                            hint=_asset("tgn_af_data_mixed"), cost="GPU, minutes",
                            note="analyse " + WS + "/tgn_af_eval as in step 3 of 6_experiments/tgn_af/README.md, with a new --out"))
            return steps
        return steps + [
            py("6_experiments/tgn_af/scripts/eval/analyze_multiprofile.py", "--runs", runs, "--methods", *methods,
               "--reference-method", "ls", "--profile-map", pmap, "--snr-bands", "0-15,20-40", "--out", WS + "/tgn_af_analysis"),
            py("6_experiments/tgn_af/scripts/analysis/build_paper_tables.py", "--run", runs, "--out", WS + "/tgn_af_paper",
               "--profile-map", pmap, "--methods", *methods, "--reference", "RG-BRN-TGnB"),
        ]
    out = a.out or WS + "/ce_evaluation"
    return [
        py("3_simulation/run_eval.py", "--data", TEST_NPZ, "--checkpoint", CKPT, "--method-name", "tgnb_adapted", "--out", out,
           needs=(TEST_NPZ,), hint=ASSET_HINT),
        py("3_simulation/baselines/check_macro_nmse.py", "--macro-csv", out + "/macro_summary.csv", cost="expects -22.566 dB"),
        py("3_simulation/baselines/check_macro_nmse.py", "--data", TEST_NPZ, cost="LS -11.906 dB, openwifi L-LTF -16.336 dB"),
    ]


@target("cpp", "C++ double / float reference of the network and the INT16 interface check (flow B)",
        "Python + PyTorch + a C++11 compiler (set CXX, or Vivado's MinGW)", "seconds-minutes")
def t_cpp(a):
    argv = ["3_simulation/run_cpp_check.py", "--data", TEST_NPZ, "--checkpoint", CKPT, "--out", a.out or WS + "/cpp_check",
            *_compiler(a)]
    # env: Vivado's MinGW, if no other g++; a dry run only prints (the check has no plan mode and writes --out)
    return [py(*argv, needs=(TEST_NPZ,), hint=ASSET_HINT, env=_vivado_env(a), plan_only=a.dry)]


def _wrapper_in_variables() -> bool:
    """True when the first Vivado variable that names anything names a launcher outside an installation (a wrapper)."""
    for name in _rr.ENV_VIVADO:
        value = os.environ.get(name, "").strip().strip('"')
        if value and _rr.vivado_install_dir(value):
            return False
        if value and _rr.vivado_launcher_file(value):
            return True
    return False


def _vivado_env(a, starts_launcher: bool = False) -> dict:
    """Vivado settings of a step that uses it: --vivado, else VIVADO / CF_VIVADO / HWAXI_VIVADO / PATH, resolved to the
    install directory and exported as VIVADO and CF_VIVADO (--vivado also as HWAXI_VIVADO), so that every script of
    the chain uses the same installation.  A launcher outside an installation (a wrapper script) names no directory:
    --vivado then ends the run, except for the targets whose script gets the file itself (starts_launcher: synth,
    route, build-board), which export the file as it is; such a variable is left for the scripts to read."""
    names = ("VIVADO", "CF_VIVADO") + (("HWAXI_VIVADO",) if a.vivado else ())
    if _rr is None:
        root = a.vivado
    elif a.vivado:
        launcher = _rr.vivado_launcher_file(a.vivado)
        if starts_launcher and launcher and not _rr.vivado_install_dir(launcher):
            return {name: str(launcher) for name in names}
        root = _from_cli(a, "--vivado", a.vivado, _rr.resolve_vivado)
    elif _wrapper_in_variables():
        return {}
    else:
        try:
            root = str(_rr.vivado_root())
        except _rr.ToolNotFound:
            root = None                     # nothing to export; the step itself reports the missing tool
    return {name: root for name in names} if root else {}


@target("rtl-sim", "bit-exact RTL co-simulation of the channel-first core, 12 frames (flow C)", "Vivado/XSim 2025.2", "~5 min")
def t_rtl_sim(a):
    return [py("3_simulation/rtl_cosim/run_rtl_sim.py", "--checkpoint", CKPT, "--frames", "12", gated=True,
               env=_vivado_env(a), cost="~280 s measured")]


@target("rtl-per", "full-receiver RTL PER in XSim (flow D): --cases smoke (1 batch) | cohort (16 batches)",
        "Vivado/XSim 2025.2 + AMD Viterbi IP licence; cohort needs the asset iq_cohort_8x200", "smoke ~22 min")
def t_rtl_per(a):
    cohort = a.cases == "cohort"
    argv = ["3_simulation/full_receiver_per/run_rtl_per.py", "--out", a.out or WS + "/full_receiver_per/" + a.cases]
    if cohort:
        argv += ["--cases", "3_simulation/full_receiver_per/cases/cases_cohort16.json", "--workers", "6"]
    else:
        argv += ["--workers", "1"]
    if a.dry:
        argv.append("--prepare-only")      # still needs Vivado (it builds and compiles the snapshot), hence still gated
    return [py(*argv, gated=True, env=_vivado_env(a),
               needs=("5_board/per_campaign/iq_cohort",) if cohort else (),
               hint=_asset("iq_cohort_8x200"))]


@target("cpp-per", "C++ full-PHY PER campaigns (flow G): prepares the trimmed simulator tree, then see system_per_cpp/README.md",
        "Vivado/XSim 2025.2 + AMD Viterbi IP licence; single batches: asset iq_cohort_8x200 (full-campaign inputs are not released)",
        "hours per campaign")
def t_cpp_per(a):
    return [
        py("3_simulation/system_per_cpp/cesim_min/tools/check_tree.py"),
        py("3_simulation/system_per_cpp/cesim_min/tools/prepare_cesim_min.py", gated=True, env=_vivado_env(a),
           cost="regenerates the IP wrappers and the Viterbi netlist"),
        note("then follow Procedure 2 of 3_simulation/system_per_cpp/README.md for single stimulus batches.  The gated full "
             "campaigns (Procedure 3) cannot be repeated from this repository alone: they need launch evidence of an earlier "
             "campaign generation that is not released (it can be requested from the authors).  Recorded results: asset "
             "cpp_per_results; check of a campaign table against the paper values: 3_simulation/system_per_cpp/check_cpp_per.py"),
    ]


@target("dse-sim", "design-space RTL latency sweep, 8 configurations (PE 64+64 / 32+32 x banks b64..b8)", "Vivado/XSim 2025.2", "~hours")
def t_dse_sim(a):
    return [ps1("6_experiments/dse/run_sims.ps1", "-Plan", gated=False) if a.dry else
            ps1("6_experiments/dse/run_sims.ps1", gated=True, env=_vivado_env(a))]


@target("dse-synth", "design-space out-of-context synthesis of the listed tags (--tags pe64x64_b32,...), then collect", "Vivado 2025.2", "35-40 min per tag")
def t_dse_synth(a):
    tags = a.tags or "pe64x64_b64,pe64x64_b32"
    return [ps1("6_experiments/dse/run_synth_lane.ps1", "-Lane", "A", "-Tags", tags, gated=True, env=_vivado_env(a)),
            py("6_experiments/dse/collect.py", gated=True, cost="extracts LUT/FF/DSP/RAMB/WNS from the synthesis reports")]


@target("synth", "CE core, out of context at 5 ns: --stage prepare | synth | route, --weights v3 | v6 | mixed",
        "Vivado 2025.2", "synth 25-65 min, route 1-2 h")
def t_synth(a):
    # parameter folder per weight set; None = the default images of the build scripts (v6)
    folder = {None: "params_v3", "v3": "params_v3", "mixed": "params_mixed_af", "v6": None}[a.weights]
    params = ["-Params", "hardware/openwifi-hw-cf2r2/channel_first/model/" + folder] if folder else []
    stage = a.stage or "synth"
    env = _vivado_env(a, starts_launcher=True)
    vivado = ["-Vivado", _path_value(a.vivado)] if a.vivado else []
    if stage == "synth":
        return [ps1("4_fpga/rebuild_core_synth.ps1", *params, *vivado, gated=True, env=env)]
    return [ps1("4_fpga/rebuild_core.ps1", "-Stage", stage, *params, *vivado, gated=True, env=env)]


@target("route", "CE core, out of context, synth + implementation (alias of synth --stage route)", "Vivado 2025.2", "1-2 h")
def t_route(a):
    a.stage = "route"
    return t_synth(a)


@target("build-board", "PS-containing ZCU102 receiver of the final paper: --weights v3 | mixed, --stage prepare | synth | route",
        "Vivado 2025.2 + AMD Viterbi IP licence", "hours")
def t_build_board(a):
    if a.weights == "v6":
        raise SystemExit("build-board: choose v3 or mixed for the PS design; build-board-psfree supports v6")
    stage = "prepare" if a.stage == "bd" else (a.stage or "route")
    args = ["-Stage", stage, "-Weights", a.weights or "v3"]
    if a.out:
        args += ["-Out", _path_value(a.out)]
    if a.vivado:
        args += ["-Vivado", _path_value(a.vivado)]
    if a.dry:
        args.append("-DryRun")
    return [ps1("4_fpga/rebuild_board.ps1", *args, gated=not a.dry, env=_vivado_env(a, starts_launcher=True))]


@target("build-board-psfree", "historical PS-free ZCU102 bitstream: --weights v3 | mixed, --stage bd | prepare | synth | route",
        "Vivado 2025.2 + AMD Viterbi IP licence", "~3 h (recorded TGn-B build)")
def t_build_board_psfree(a):
    stage = a.stage or "route"
    script = "4_fpga/rebuild_board_psfree_mixed.ps1" if a.weights == "mixed" else "4_fpga/rebuild_board_psfree.ps1"
    args = ["-Stage", stage]
    if a.weights != "mixed":
        args += ["-Weights", "v3" if a.weights in ("v3", None) else a.weights]
    env = _vivado_env(a, starts_launcher=True)
    if a.vivado:
        args += ["-Vivado", _path_value(a.vivado)]
    if a.dry:
        args.append("-DryRun")
    return [ps1(script, *args, gated=not a.dry, env=env)]


@target("board", "historical PS-free board tests over JTAG: --test smoke | reference | ce | ce-mcs3 | per | paired (--dry = no hardware access; the smoke dry run starts Vivado and needs --run)",
        "ZCU102 + JTAG cable + Vivado 2025.2 + a bitstream built with 'build-board-psfree' (set RGBRN_JTAG_SERIAL if several cables)", "seconds to ~3 min per test")
def t_board(a):
    d = a.dry
    t = a.test
    if a.bitstream and t not in ("smoke", "reference"):
        raise SystemExit("board: --bitstream applies only to --test smoke | reference; the %r driver takes "
                         "zcu102_jtag_full.bit from $RGBRN_BITSTREAM_DIR or 5_board/bitstreams/" % t)
    # without --bitstream the drivers look the files up themselves ($RGBRN_BITSTREAM_DIR, 5_board/bitstreams, release/)
    bit = _path_value(a.bitstream) if a.bitstream else ""
    bit_args = ["--bit", bit, "--ltx", str(Path(bit).with_suffix(".ltx"))] if bit else []
    if t == "smoke":
        argv = ["5_board/harness/smoke_check.py", *bit_args] + (["--dry"] if d else [])
    elif t == "reference":
        # --no-run prepares the files without starting Vivado (the driver's own --dry would start a batch Vivado)
        argv = ["5_board/harness/board_case.py", "--case", "5_board/harness/cases/m7_snr22_b000.json", *bit_args] + \
               (["--no-run"] if d else [])
    elif t == "ce":
        argv = ["5_board/ce_coverage/run_ce_export.py"] + (["--dry"] if d else [])
    elif t == "ce-mcs3":
        argv = ["5_board/ce_coverage/run_ce_coverage.py"] + (["--dry"] if d else [])
    elif t == "per":
        argv = ["5_board/harness/run_per_campaign.py"] + (["--prepare-only", "--outdir", WS + "/board_per_dry"] if d else [])
    elif t == "paired":
        argv = ["5_board/harness/run_paired_per.py"] + (["--prepare-only", "--outdir", WS + "/board_paired_dry"] if d else [])
    else:
        raise SystemExit("board: unknown --test %r" % t)
    need = ("5_board/per_campaign/iq_cohort",) if t in ("per", "paired") else ()
    hint = _asset("iq_cohort_8x200")
    steps = []
    if not d:
        steps.append(note("bitstreams are not distributed (NOTICE.md section 4): build one with 'build-board-psfree' and place it in "
                          "5_board/bitstreams/ (or $RGBRN_BITSTREAM_DIR); for smoke and reference --bitstream names a file, with its "
                          ".ltx next to it (names and recorded hashes: 5_board/bitstreams/ASSETS.md)"))
    # the board drivers return 3 for DRY_RUN / PREPARED (documented exit code: 0 PASS, 1 FAIL, 2 TIMEOUT/ERROR, 3 DRY_RUN/PREPARED)
    # the smoke driver has no mode without Vivado: its --dry runs the Tcl script in a batch Vivado, so it stays gated
    steps.append(py(*argv, gated=(not d) or t == "smoke", needs=need if (d and t in ("per", "paired")) else (), hint=hint,
                    env=_vivado_env(a), ok_codes=(0, 3) if d else (0,)))
    return steps


@target("board-ps", "verify the recorded PS board CSI, PER, paired A-F and INA226 power evidence of the final paper",
        "Python + numpy", "seconds")
def t_board_ps(a):
    return [py("5_board/ps/verify_evidence.py"),
            note("For a fresh board session, use the PS replay procedure in 5_board/ps/README.md.")]


@target("power", "historical PS-free measured-power pipeline: the offline recomputation from the recorded log; --board builds the boot image and script and prints the PS boot and campaign commands (opt-in)",
        "offline part: Python; --board: ZCU102 + Vivado/xsdb + Vitis toolchain", "offline seconds")
def t_power(a):
    steps = [py("6_experiments/power/analyze_power_log.py")]
    if a.board:
        steps += [
            py("6_experiments/power/ps_app/build_ocm.py", gated=True, env=_vivado_env(a),    # Vitis is looked up next to Vivado
               cost="needs the Vitis AArch64 toolchain ($env:VITIS, or the Vitis folder next to Vivado)"),
            py("6_experiments/power/make_ocm_boot_script.py", gated=True),
            note("xsdb work/power/sc_ocm_boot.xsdb   (board powered, hw_server on localhost:3121; halts Cortex-A53 core 0: read the safety note in 6_experiments/power/README.md)"),
        ]
        if a.dry:
            steps.append(py("6_experiments/power/run_sc_power_campaign2.py", "--dry", env=_vivado_env(a)))
        else:   # the campaign needs the application that the xsdb call boots, so it is not started from here
            steps.append(note("then, with the application running: python -B 6_experiments/power/run_sc_power_campaign2.py   (programs the PL, "
                              "runs the 160-batch campaign, dumps and analyses the log; --dry first shows the tools and the bitstream it would use)"))
    return steps


@target("mixed", "historical PS-free mixed A-F weights: offline analyses of the recorded results; --board adds the board tests (build, PER, CE read-back)",
        "offline part: Python; --board: ZCU102 + your build of the mixed bitstream + IQ cohort", "offline seconds")
def t_mixed(a):
    d = "6_experiments/mixed_weights/"
    steps = [py(d + "mixed_vs_v3_h_diff.py"), py(d + "analyze_mixed_ce.py"), py(d + "analyze_mixed_per.py"), py(d + "mixed_rtl_support.py")]
    if a.board:
        steps += [py(d + "make_mixed_per_cases.py", gated=True, cost="needs your build of the mixed bitstream"),
                  py(d + "run_e2_board_tests.py", *(["--dry"] if a.dry else []), gated=not a.dry, env=_vivado_env(a))]
    return steps


# --------------------------------------------------------------------------------------------------------------
# one entry point per folder of 6_experiments (exp-<folder name with hyphens>), plus exp-check for all of them
# --------------------------------------------------------------------------------------------------------------

X = "6_experiments/"


def _exp_checks() -> dict:
    """Board-free checks of the recorded results, per folder: they run without --run and without release assets."""
    return {
        "ablation": [py(X + "ablation/check_ablation.py")],
        "ablation_af": [py(X + "ablation_af/check_ablation_af.py")],
        "af_per": [py(X + "af_per/check_af_per.py")],
        "baselines_tgnb": [py(X + "baselines_tgnb/claim_numbers.py")],
        "board_af2": [py(X + "board_af2/check_board_af2.py")],
        "board_tc": [py(X + "board_tc/check_board_tc.py")],
        "dse": [py(X + "dse/claim_numbers.py", "--quiet")],
        "lsdnn_baseline": [py(X + "lsdnn_baseline/check_lsdnn.py")],
        "mixed_weights": [py(X + "mixed_weights/" + s) for s in
                          ("mixed_vs_v3_h_diff.py", "analyze_mixed_ce.py", "analyze_mixed_per.py", "mixed_rtl_support.py")],
        "per_bootstrap": [py(X + "per_bootstrap/check_per_bootstrap.py")],
        "power": [py(X + "power/analyze_power_log.py")],
        "resource_scope": [py(X + "resource_scope/make_e13_scope.py"), py(X + "resource_scope/parse_e6_share.py", "--from-csv")],
        "seeds": [py(X + "seeds/check_seed_runs.py")],
        "tgn_af": [py(X + "tgn_af/scripts/verify_campaign.py", "--summaries-only", "--out", WS + "/tgn_af_evidence.json")],
        "timing_closure": [py(X + "timing_closure/check_timing_closure.py")],
    }


@target("exp-check", "board-free checks of the recorded experiments and final PS board evidence (no large assets, GPU or board)",
        "Python + numpy", "about 10 s")
def t_exp_check(a):
    return [py("5_board/ps/verify_evidence.py"), *(s for steps in _exp_checks().values() for s in steps)]


@target("exp-ablation", "Table II retrained controls: check; --run repeats the eight trainings, the phase stress and the summaries",
        "check: Python; --run: PyTorch + CUDA GPU, asset data_tgnb_v3 (and tgn_af_data_mixed)", "check seconds; 2,981-8,059 s per training (recorded)")
def t_x_ablation(a):
    d = X + "ablation/"
    train = ("work/data/train/dataset.npz", "work/data/val/dataset.npz", TEST_NPZ)
    runs = (("bin_pc_s1", "binary", "pc", 1), ("fp32_pc_s1", "fp32", "pc", 1), ("bin_nogate_s1", "binary", "none", 1),
            ("bin_pc_s2", "binary", "pc", 2), ("bin_pc_s3", "binary", "pc", 3), ("bin_l2gate_s1", "binary", "l2", 1),
            ("fp32_pc_s2", "fp32", "pc", 2), ("bin_nogate_s2", "binary", "none", 2))   # the entries of ablation/queue.json
    steps = list(_exp_checks()["ablation"])
    for name, model, gate, seed in runs:
        steps.append(py(d + "run_job.py", "--name", name, "--model", model, "--gate", gate, "--seed", str(seed), "--device", a.device,
                        gated=True, needs=train, hint=_asset("data_tgnb_v3")))
    steps.append(py(d + "stress_phase.py", "--v3", "--runs", *[r[0] for r in runs], "--device", a.device, gated=True))
    steps.append(py(d + "build_summary.py", gated=True))
    steps.append(py(X + "ablation_af/eval_af_zero_shot.py", "--device", a.device, gated=True,
                    needs=("work/tgn_af/data/mixed/test/dataset.npz",), hint=_asset("tgn_af_data_mixed")))
    if a.dry:       # none of these scripts has a plan mode, and the first eight train networks
        for st in steps[len(_exp_checks()["ablation"]):]:
            st.plan_only = True
    return steps


@target("exp-ablation-af", "zero-shot TGn A-F column of Table II: check; --run re-scores LS and the deployed weights on the CPU and compares",
        "check: Python; --run: PyTorch, asset tgn_af_data_mixed", "check seconds; re-score about 15 s")
def t_x_ablation_af(a):
    d = X + "ablation_af/"
    return _exp_checks()["ablation_af"] + [
        py(d + "eval_af_zero_shot.py", "--runs", "none", "--device", "cpu", gated=True,
           needs=("work/tgn_af/data/mixed/test/dataset.npz",), hint=_asset("tgn_af_data_mixed")),
        py(d + "check_ablation_af.py", "--fresh", WS + "/ablation_af/results", gated=True),
    ]


@target("exp-af-baselines", "covariance LMMSE on TGn A-F: --run repeats the CPU experiment and compares it with the recorded tables",
        "Python + numpy, scipy, h5py; assets data_tgnb_v3, tgn_af_data_mixed, tgn_af_data_per_profile", "about 25 s")
def t_x_af_baselines(a):
    d = X + "af_baselines/"
    return [py(d + "af_baselines.py", "--out", a.out or WS + "/af_baselines", gated=True,
               needs=("work/data", "work/tgn_af/data/mixed", "work/tgn_af/data/per_profile"),
               hint=_asset("data_tgnb_v3,tgn_af_data_mixed,tgn_af_data_per_profile")),
            py(d + "compare_recorded.py", "--fresh", a.out or WS + "/af_baselines", gated=True)]


@target("exp-af-per", "TGn D/F full-receiver PER pilot (no number of it is printed in the paper): check; --run repeats stimuli and XSim jobs",
        "check: Python + numpy; --run: Vivado/XSim + AMD Viterbi IP licence + MATLAB + asset tgn_af_banks", "check seconds; hours")
def t_x_af_per(a):
    d = X + "af_per/scripts/"
    out = WS + "/af_per_summary"
    env = _vivado_env(a)
    steps = list(_exp_checks()["af_per"])
    steps += [
        note("before the --run steps: " + _asset("tgn_af_banks")),
        py("1_dataset_generation/system_iq/prepare_tgnb_system_assets.py", "--out", WS + "/system_tgnb300_assets", *_matlab(a), gated=True),
        py("1_dataset_generation/system_iq/prepare_tgnb_mcs3_system_assets.py", "--out", WS + "/system_tgnb_mcs3_200_assets", *_matlab(a), gated=True),
        py("3_simulation/system_per_cpp/cesim_min/tools/prepare_cesim_min.py", gated=True, env=env),
        py(d + "check_independence.py", gated=True),
        Step([PY, "-B", "-m", "paper_experiments.export_cpp", "--checkpoint", "2_training/checkpoints/tgn_af/mixed_af/best.pt",
              "--out", WS + "/af_per/assets/mixed_af_weights.h"], gated=True, env={"PYTHONPATH": "3_simulation"}),
    ]
    for plan in ("main1", "main2"):
        p = X + "af_per/plans/%s.json" % plan
        steps += [py(d + "af_per.py", "make-cases", "--plan", p, gated=True),
                  py(d + "af_per.py", "run", "--plan", p, "--workers", "10", gated=True, env=env, cost="XSim, hours")]
    steps += [py(d + "summarize.py", "--plans", "main1", "main2", "--out", out, "--root", WS + "/af_per", gated=True),
              py(d + "pooled.py", "--out", out, "--root", WS + "/af_per", gated=True),
              py(d + "make_analysis.py", "--out", out, "--summary-dir", out, gated=True),
              py(d + "failure_report.py", "main1", "main2", "--out", out, "--root", WS + "/af_per", gated=True)]
    if a.dry:       # these steps are not run in a plan mode, and two of them start MATLAB
        for st in steps[len(_exp_checks()["af_per"]):]:
            st.plan_only = st.argv is not None
    return steps


@target("exp-baselines-tgnb", "realizable estimators of Table I: recorded numbers; --run repeats the CPU experiment and compares (1e-9 dB)",
        "recorded numbers: Python + numpy; --run: numpy, scipy, h5py, asset data_tgnb_v3", "seconds; re-run about 51 s")
def t_x_baselines(a):
    d = X + "baselines_tgnb/"
    out = a.out or WS + "/baselines_tgnb"
    return _exp_checks()["baselines_tgnb"] + [
        py(d + "tgnb_practical_baselines.py", "--out", out, gated=True, needs=(TEST_NPZ,), hint=ASSET_HINT),
        py(d + "compare_to_recorded.py", "--run", out, gated=True),
    ]


@target("exp-board-af2", "historical PS-free TGn A-F board PER: check of the records; --run repeats the campaign on a ZCU102 (--dry: prepare-only)",
        "check: Python + numpy; campaign: ZCU102 + Vivado + both bitstreams (own builds) + asset iq_cohort_8x200 + A-F banks + MATLAB libraries", "check seconds; campaign about 25 min of board time")
def t_x_board_af2(a):
    d = X + "board_af2/scripts/"
    steps = list(_exp_checks()["board_af2"])
    if a.dry:
        steps += [note("prepare-only needs the stage-S stimuli (python -B %sgen_cohorts_af2.py S; inputs in the folder README)" % d),
                  py(d + "run_board_campaign.py", "--cases", X + "board_af2/plans/stageS_cases.json", "--name", "check",
                     "--outdir", a.out or WS + "/board_af2_prep", "--prepare-only", ok_codes=(0, 3))]
        return steps
    env = _vivado_env(a)
    raw = WS + "/board_af2/raw/"
    steps += [
        note("inputs (banks, waveform libraries, IQ cohort, bitstreams) are listed in 6_experiments/board_af2/README.md"),
        py(d + "gen_cohorts_af2.py", "S", gated=True),
        ps1(d + "run_stage.ps1", "-Stage", "S", gated=True, env=env, cost="ZCU102"),
        py(d + "select_points.py", raw + "S_campaign_v3", raw + "S_campaign_mixed", gated=True),
        py(d + "gen_cohorts_af2.py", "M", WS + "/board_af2/analysis/selected_points.json", gated=True),
        ps1(d + "run_stage.ps1", "-Stage", "M", gated=True, env=env, cost="ZCU102"),
        py(d + "analyze_af2.py", "S", raw + "S_campaign_v3", raw + "S_campaign_mixed", gated=True),
        py(d + "analyze_af2.py", "M", raw + "M_campaign_v3", raw + "M_campaign_mixed", gated=True),
        py(d + "compare_campaign1.py", gated=True),
    ]
    return steps


@target("exp-board-tc", "historical PS-free board run of the timing-closed mixture bitstream: check of the records; --run repeats it on a ZCU102 (--dry: prepare-only)",
        "check: Python; --run: ZCU102 + Vivado + a timing-closed bitstream (pass it as: -- --bit <.bit> --ltx <.ltx>) + the board_af2 stimuli + asset iq_cohort_8x200",
        "check seconds; recorded run about 7 min of board time")
def t_x_board_tc(a):
    s = X + "board_tc/run_tc_board.py"
    steps = list(_exp_checks()["board_tc"])
    if a.dry:
        steps += [note("prepare-only needs the stage-M stimuli and the sanity stimuli (inputs in the folder README)"),
                  py(s, "--prepare-only", ok_codes=(0, 3))]
    else:
        steps.append(py(s, gated=True, env=_vivado_env(a), note="append: -- --bit <closed .bit> --ltx <.ltx>"))
    return steps


@target("exp-dse", "design space (Table IV): check of the recorded numbers; --run repeats XSim latency and OOC synthesis (--dry: XSim plan)",
        "check: Python; --run: Vivado/XSim 2025.2", "check seconds; XSim and synthesis hours")
def t_x_dse(a):
    d = X + "dse/"
    env = _vivado_env(a)
    steps = list(_exp_checks()["dse"])
    if a.dry:
        return steps + [ps1(d + "run_sims.ps1", "-Plan")]
    tags = a.tags or "pe64x64_b64,pe64x64_b32,pe64x64_b16,pe32x32_b64"   # the synthesised engine configurations of Table IV
    return steps + [
        ps1(d + "run_sims.ps1", gated=True, env=env, cost="eight XSim runs"),
        ps1(d + "run_synth_lane.ps1", "-Lane", "A", "-Tags", tags, gated=True, env=env, cost="hours"),
        py(d + "collect.py", gated=True),
        py(d + "claim_numbers.py", "--results", WS + "/dse/results", gated=True),
    ]


@target("exp-fixedpoint", "integer datapath against floating point (Sec. VI-B): --run checks a subset, then repeats the full set (--dry: input check)",
        "Python + PyTorch, asset data_tgnb_v3; full run also a C++ compiler (g++)",
        "subset about 79 s; full set about 12 min on 5 workers, then about 6 min for the float and C++ references")
def t_x_fixedpoint(a):
    d = X + "fixedpoint/"
    out = a.out or WS + "/fixedpoint"
    if a.dry:
        return [py(d + "check_subset.py", "--dry", needs=(TEST_NPZ,), hint=ASSET_HINT)]
    cpp = _compiler(a)
    return [
        py(d + "check_subset.py", "--float", "--out", out + "/check_subset", gated=True, needs=(TEST_NPZ,), hint=ASSET_HINT),
        ps1(d + "launch_integer_workers.ps1", "-Out", out, "-Wait", gated=True,
            note="starts 5 worker processes and returns when all of them have ended (fails if one of them fails)"),
        py(d + "run_float_cpp.py", "--out", out, *cpp, gated=True, env=_vivado_env(a)),
        py(d + "analyze.py", "--run-dir", out, "--out", out + "/analysis", gated=True),
    ]


@target("exp-gate-diag", "reliability-gate diagnostics and common-phase stress: --run repeats them on the CPU and compares; GPU full run printed",
        "Python + PyTorch, asset data_tgnb_v3", "CPU check about 92 s; full set GPU 110.7 s (recorded)")
def t_x_gate_diag(a):
    d = X + "gate_diag/"
    steps = [py(d + "check_reproduction.py", gated=True, needs=(TEST_NPZ,), hint=ASSET_HINT)]
    if a.full:
        steps.append(py(d + "gate_diag_phase.py", "--device", a.device, "--out", a.out or WS + "/gate_diag_full", gated=True,
                        needs=(TEST_NPZ,), hint=ASSET_HINT))
    else:
        steps.append(note("full split: add --full (python -B tools/repro.py exp-gate-diag --full --run)"))
    return steps


@target("exp-gatelevel-saif", "record of an optional gate-level / SAIF study that is not a basis of the paper (nothing to run)", "-", "-")
def t_x_gatelevel(a):
    return [note("records only: 6_experiments/gatelevel_saif/README.md; the scripts and netlists of the study are not distributed")]


@target("exp-lsdnn-baseline", "dense-baseline rows of Table II: check; --run re-scores, trains the six networks and evaluates (--dry: preflight)",
        "check: Python; --run: PyTorch + CUDA GPU, assets data_tgnb_v3, tgn_af_data_mixed", "check seconds; training 12.4 min, evaluation 84 s (recorded)")
def t_x_lsdnn(a):
    d = X + "lsdnn_baseline/"
    need = (TEST_NPZ, "work/tgn_af/data/mixed/test/dataset.npz")
    hint = _asset("data_tgnb_v3,tgn_af_data_mixed")
    steps = list(_exp_checks()["lsdnn_baseline"])
    if a.dry:
        return steps + [py(d + "train_mlp.py", "--preflight", "--device", a.device, needs=need, hint=hint)]
    return steps + [
        py(d + "check_independent.py", gated=True, needs=need, hint=hint),
        py(d + "train_mlp.py", "--preflight", "--device", a.device, gated=True, needs=need, hint=hint),
        py(d + "train_mlp.py", "--queue", "--device", a.device, gated=True),
        py(d + "eval_mlp.py", "--device", a.device, gated=True),
        py(d + "eval_mlp.py", "--source", "recorded", "--out", WS + "/lsdnn_baseline/results_recorded", "--device", a.device, gated=True),
    ]


@target("exp-mixed-weights", "mixture weights on the board (same steps as 'mixed'; --board adds the board tests)",
        "offline: Python; --board: ZCU102 + your build of the mixed bitstream + IQ cohort", "offline seconds")
def t_x_mixed(a):
    return t_mixed(a)


@target("exp-per-bootstrap", "pooled packet-error reductions and intervals (Sec. VI-C): check; --run rebuilds the table from the campaign asset",
        "check: Python + numpy; --run: asset cpp_per_results", "seconds")
def t_x_per_bootstrap(a):
    return _exp_checks()["per_bootstrap"] + [
        py(X + "per_bootstrap/check_per_bootstrap.py", "--campaign-root", WS + "/cpp_per_results", gated=True,
           needs=(WS + "/cpp_per_results",), hint=_asset("cpp_per_results")),
    ]


@target("exp-power", "measured power (same steps as 'power'; --board prepares the boot files and prints the PS boot and campaign commands, opt-in)",
        "offline: Python; --board: ZCU102 + Vivado/xsdb + Vitis toolchain", "offline seconds")
def t_x_power(a):
    return t_power(a)


@target("exp-resource-scope", "resource shares and scope table (Sec. VI-D) recomputed from the tracked rows", "Python", "seconds")
def t_x_resource_scope(a):
    return _exp_checks()["resource_scope"]


@target("exp-seeds", "seed spread of the TGn A-F weight sets: check; --run repeats seeds 12 and 13 (--dry: print the four commands)",
        "check: Python; --run: PyTorch + CUDA GPU, assets data_tgnb_v3, tgn_af_data_mixed", "check seconds; about 1 h per training on a shared GPU")
def t_x_seeds(a):
    s = X + "seeds/run_af_seed_training.py"
    steps = list(_exp_checks()["seeds"])
    if a.dry:
        return steps + [py(s, "--dry-run")]
    return steps + [py(s, gated=True, needs=("work/data/train/dataset.npz", "work/tgn_af/data/mixed/train/dataset.npz"),
                       hint=_asset("data_tgnb_v3,tgn_af_data_mixed")),
                    note("test-set evaluation and aggregation: 6_experiments/seeds/README.md, section 'How to repeat'")]


@target("exp-tgn-af", "TGn A-F study: audit of the tracked record (tables: 'eval --profile tgn-af'; data and training: --profile tgn-af)",
        "Python; the full chain needs MATLAB, a GPU and Vivado", "seconds")
def t_x_tgn_af(a):
    return _exp_checks()["tgn_af"] + [
        note("analysis tables: python -B tools/repro.py eval --profile tgn-af (output directories must be new); "
             "full chain: data (TGn-B), then data, train and eval --full --run with --profile tgn-af, then 6_experiments/tgn_af/README.md")]


@target("exp-timing-closure", "timing closure of the mixture bitstream (one attempt closed): consistency check of the recorded attempts",
        "check: Python; an attempt: Vivado 2025.2 + your own mixed-build checkpoint", "check seconds; an attempt takes hours")
def t_x_timing_closure(a):
    return _exp_checks()["timing_closure"] + [
        note("one attempt: 6_experiments\\timing_closure\\run_attempt.cmd <name> -optdcp <opt checkpoint of your mixed build> ... "
             "(full command and status: 6_experiments/timing_closure/README.md)")]


@target("figures", "regenerate the paper data plots, tables and checked numbers from 7_paper_results/data (--isolated refuses reads outside the repository)",
        "Python + numpy, pandas, matplotlib", "~1 min")
def t_figures(a):
    argv = ["7_paper_results/reproduce_all.py", "--out", a.out or WS + "/figures"]
    if a.isolated:
        argv.append("--isolated")
    if a.strict:
        argv.append("--strict")
    return [py(*argv)]


@target("tables", "regenerate the paper tables and compare them with the tracked 7_paper_results/tables (--write writes there)",
        "Python", "seconds")
def t_tables(a):
    if a.write:
        return [py("7_paper_results/make_tables.py", plan_only=a.dry)]
    return [py("7_paper_results/make_tables.py", "--check")]


@target("numbers", "recompute every number of the paper from the data bundle (7_paper_results/paper_numbers.json)", "Python", "seconds")
def t_numbers(a):
    return [py("7_paper_results/tools/check_numbers.py", "--sums")]


@target("paper", "compile the manuscript (not part of this repository; see docs/PAPER_MAP.md)", "-", "-")
def t_paper(a):
    return [note("the manuscript sources are not shipped; docs/PAPER_MAP.md maps every table, figure and number to its data file and command")]


# --------------------------------------------------------------------------------------------------------------
# runner
# --------------------------------------------------------------------------------------------------------------

def show(argv: list) -> str:
    shown = ["python" if x == PY else x for x in argv]
    if IS_WIN:
        return subprocess.list2cmdline(shown)
    return " ".join(shlex.quote(x) for x in shown)


def run_steps(steps: list, a) -> int:
    n = len(steps)
    for i, st in enumerate(steps, 1):
        tag = "[%d/%d]" % (i, n)
        if st.argv is None:
            print("%s NOTE   %s" % (tag, st.note))
            continue
        line = show(list(st.argv) + (a.extra if (i == n and a.extra) else []))
        extra = (" (" + st.cost + ")") if st.cost else ""
        will_run = (not a.print_only) and (not st.plan_only) and (not st.gated or a.run)
        held = "DRY   " if st.plan_only else ("GATED " if st.gated else "PRINT ")
        kind = "RUN   " if will_run else ("PRINT " if a.print_only else held)
        print("%s %s%s" % (tag, kind, line))
        if st.note:
            print("        " + st.note)
        if not will_run:
            if st.plan_only and not a.print_only:
                print("        dry run: not executed (this step has no plan mode)")
            elif st.gated and not a.print_only:
                print("        gated (needs Vivado, a board or a long run): add --run to execute it")
            continue
        missing = [p for p in st.needs if not (ROOT / p).exists()]
        if missing:
            print("ERROR: missing input(s): %s" % ", ".join(missing))
            if st.hint:
                print("       " + st.hint)
            return 2
        env = dict(os.environ)
        env.update(st.env)
        argv = list(st.argv) + (a.extra if (i == n and a.extra) else [])
        t0 = time.time()
        rc = subprocess.call(argv, cwd=str(ROOT), env=env)
        print("        -> exit %d in %.1f s" % (rc, time.time() - t0))
        if rc not in st.ok_codes:
            return rc or 1
    return 0


def print_list() -> None:
    for name, t in TARGETS.items():
        print("%-19s %s" % (name, t["doc"]))
        print("%-19s   needs: %s%s" % ("", t["needs"], ("; typical cost: " + t["cost"]) if t["cost"] else ""))
    print()
    print("Steps that need Vivado, a board or a long run are printed and executed only with --run; the data and train")
    print("  targets are the exception and start MATLAB or the training at once.")
    print("--print prints everything and executes nothing; --dry selects the plan / prepare-only mode of the tools that have one")
    print("  (a dry run installs and downloads nothing, starts no training and no MATLAB, and rewrites no tracked file).")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="repro.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("target", nargs="?", default="list", help="one of: list, " + ", ".join(TARGETS))
    ap.add_argument("--run", action="store_true", help="also execute the gated steps (Vivado / board / long campaigns)")
    ap.add_argument("--print", dest="print_only", action="store_true", help="print the commands, execute nothing")
    ap.add_argument("--dry", action="store_true",
                    help="plan / prepare-only mode of the underlying tools (no hardware access, no installation, download, "
                         "training or MATLAB)")
    ap.add_argument("--profile", choices=["tgn-b", "tgn-af", "system-iq"], help="data / train / eval: which dataset family")
    ap.add_argument("--scale", choices=["smoke", "full"], default="full", help="data / train: miniature or paper scale")
    ap.add_argument("--smoke", action="store_true", help="train: CPU plumbing test")
    ap.add_argument("--full", action="store_true", help="check: also run the test suites; eval --profile tgn-af: audit + GPU evaluator "
                                                        "instead of the analyses of the recorded results")
    ap.add_argument("--device", default="cuda", help="train / eval: torch device (default cuda)")
    ap.add_argument("--out", help="output directory (default: below work/)")
    ap.add_argument("--matlab", help="MATLAB install directory or matlab.exe (default: $MATLAB / PATH)")
    ap.add_argument("--vivado", help="Vivado 2025.2 install directory or vivado(.bat) "
                                     "(default: $VIVADO / $CF_VIVADO / $HWAXI_VIVADO / PATH)")
    ap.add_argument("--compiler", help="cpp: C++ compiler (default: $CXX)")
    ap.add_argument("--cases", choices=["smoke", "cohort"], default="smoke", help="rtl-per: one smoke batch or the 16-batch cohort")
    ap.add_argument("--weights", choices=["v3", "v6", "mixed"], default=None, help="synth / build-board: parameter set (default v3)")
    ap.add_argument("--stage", choices=["bd", "prepare", "synth", "route"], help="synth / build-board: last stage")
    ap.add_argument("--test", choices=["smoke", "reference", "ce", "ce-mcs3", "per", "paired"], default="smoke", help="board: which test")
    ap.add_argument("--bitstream", help="board --test smoke | reference: bitstream to program, with its .ltx next to it "
                                        "(default: $RGBRN_BITSTREAM_DIR, then 5_board/bitstreams/)")
    ap.add_argument("--tags", help="dse-synth: comma separated configuration tags")
    ap.add_argument("--board", action="store_true", help="power / mixed: include the board steps")
    ap.add_argument("--only", help="assets: comma separated asset ids")
    ap.add_argument("--mode", choices=["list", "verify", "download", "extract"], default="list", help="assets: action (default list)")
    ap.add_argument("--local", help="assets: directory that holds the downloaded archives")
    ap.add_argument("--isolated", action="store_true", help="figures: refuse every file read outside the repository")
    ap.add_argument("--strict", action="store_true", help="figures: a figure without plot script fails the run")
    ap.add_argument("--write", action="store_true", help="tables: write 7_paper_results/tables instead of comparing")
    ap.add_argument("extra", nargs="*", help="arguments after -- are appended to the last command")
    return ap


def main(argv: Optional[list] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = build_parser()
    a = ap.parse_args(argv)
    if a.target == "list":
        print_list()
        return 0
    if a.target not in TARGETS:
        print("unknown target %r; run: python -B tools/repro.py list" % a.target)
        return 2
    if PY_ERROR:
        if a.target != "env" and not a.print_only:
            print("error: %s" % PY_ERROR)
            return 2
        print("warning: %s" % PY_ERROR.splitlines()[0])
    try:
        steps = TARGETS[a.target]["fn"](a)
    except SystemExit as exc:
        print(exc)
        return 2
    return run_steps(steps, a)


if __name__ == "__main__":
    sys.exit(main())
