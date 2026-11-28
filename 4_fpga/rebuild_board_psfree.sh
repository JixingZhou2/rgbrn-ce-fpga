#!/usr/bin/env bash
# Rebuild the optional PS-free (JTAG-to-AXI) ZCU102 lab design with Vivado 2025.2.
# Bash counterpart of rebuild_board_psfree.ps1. See docs/BOARD_TEST.md.
#
# Runs hardware/openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/build/build_zcu102_jtag.tcl
# (with -m: build_zcu102_jtag_mixed_20261124.tcl, mixed A-F weights) in batch Vivado:
#
#   vivado -mode batch -notrace -source <tcl> -tclargs -stage route -variant full -weights v3 \
#          -ce-mhz 200 -jobs 4 -project <new dir> -out <new dir>
#
# A stage marker (and BUILD-FAIL) counts only where the Tcl script prints it, at the start of a line.
#
# Requirements: Vivado 2025.2, ZCU102 board files xilinx.com:zcu102:part0:3.4, Python 3.11+
# (RGBRN_PYTHON, CF_PYTHON or HWAXI_PYTHON, else python3 / python on PATH) and, for the stages
# synth/route, the AMD Viterbi IP licence (viterbi_v7_0).  Vivado runs in 4_fpga/build
# (git-ignored), so vivado.log, vivado.jou and the like stay there.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: rebuild_board_psfree.sh [-s STAGE] [-V VARIANT] [-w WEIGHTS] [-c CE_MHZ] [-j JOBS]
                               [-p PROJECT_DIR] [-o OUT_DIR] [-v VIVADO] [-S STAMP] [-m] [-n] [-h]

  -s  stage: bd | prepare | synth | route (default route)
  -V  variant: full (default) | smoke
  -w  weights: v3 (default, paper TGn-B weights) | v6   (ignored with -m)
  -c  CE clock in MHz: 200 (default) | 225 | 250 (receiver/AXI clock is 100 MHz)
  -j  Vivado jobs (default 4)
  -p  fresh Vivado project dir inside hardware/openwifi-hw-cf2r2
      (default channel_first/jt_<variant>_<stamp>)
  -o  fresh output dir inside hardware/openwifi-hw-cf2r2
      (default results/jtag_<variant>_<CE>_<stamp>)
  -v  vivado launcher, install directory or its bin folder (default: $VIVADO, $CF_VIVADO,
      $HWAXI_VIVADO, then PATH)
  -S  timestamp suffix for the default directories
  -m  mixed A-F weights (build_zcu102_jtag_mixed_20261124.tcl, -weights mixed)
  -n  dry run: print the resolved command and exit; nothing is started or created
  -h  this help

Environment:
  RGBRN_PYTHON / CF_PYTHON / HWAXI_PYTHON  Python 3.11+ (else python3 / python on PATH);
                                           handed to the Tcl script as CF_PYTHON
EOF
}

stage="route"; variant="full"; weights="v3"; ce_mhz="200"; jobs="4"
project=""; out=""; vivado_opt=""; stamp=""; mixed=0; dry=0

while getopts ":s:V:w:c:j:p:o:v:S:mnh" opt; do
    case "$opt" in
        s) stage="$OPTARG" ;;
        V) variant="$OPTARG" ;;
        w) weights="$OPTARG" ;;
        c) ce_mhz="$OPTARG" ;;
        j) jobs="$OPTARG" ;;
        p) project="$OPTARG" ;;
        o) out="$OPTARG" ;;
        v) vivado_opt="$OPTARG" ;;
        S) stamp="$OPTARG" ;;
        m) mixed=1 ;;
        n) dry=1 ;;
        h) usage; exit 0 ;;
        :) echo "rebuild_board_psfree.sh: -$OPTARG requires an argument" >&2; usage >&2; exit 2 ;;
        \?) echo "rebuild_board_psfree.sh: unknown option -$OPTARG" >&2; usage >&2; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
if [[ $# -gt 0 ]]; then
    echo "rebuild_board_psfree.sh: unexpected argument: $1" >&2
    usage >&2
    exit 2
fi

case "$stage" in bd|prepare|synth|route) ;; *) echo "rebuild_board_psfree.sh: bad stage '$stage'" >&2; exit 2 ;; esac
case "$variant" in full|smoke) ;; *) echo "rebuild_board_psfree.sh: bad variant '$variant'" >&2; exit 2 ;; esac
case "$weights" in v3|v6) ;; *) echo "rebuild_board_psfree.sh: bad weights '$weights'" >&2; exit 2 ;; esac
case "$ce_mhz" in 200|225|250) ;; *) echo "rebuild_board_psfree.sh: CE clock must be 200, 225 or 250 MHz" >&2; exit 2 ;; esac
case "$jobs" in ''|*[!0-9]*) echo "rebuild_board_psfree.sh: -j needs a positive integer" >&2; exit 2 ;; esac

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$script_dir/.." && pwd)"
hw="$repo_root/hardware/openwifi-hw-cf2r2"
cf="$hw/channel_first"
# shellcheck source=resolve_tools.sh
. "$script_dir/resolve_tools.sh"
tcl_name="build_zcu102_jtag.tcl"
weights_arg="$weights"
tag="$variant"
if [[ "$mixed" -eq 1 ]]; then
    tcl_name="build_zcu102_jtag_mixed_20261124.tcl"
    weights_arg="mixed"
    tag="${variant}_mixed"
fi
tcl="$hw/ip/openofdm_rx/board_zcu102/build/$tcl_name"
if [[ ! -f "$tcl" ]]; then
    echo "rebuild_board_psfree.sh: missing $tcl" >&2
    exit 1
fi

[[ -n "$stamp" ]] || stamp="$(date +%Y%m%d_%H%M)"
[[ -n "$project" ]] || project="$cf/jt_${tag}_$stamp"
[[ -n "$out" ]] || out="$hw/results/jtag_${tag}_${ce_mhz}_$stamp"

project="$(rgbrn_abs "$project")"
out="$(rgbrn_abs "$out")"
hw_abs="$(rgbrn_abs "$hw")"
for d in "$project" "$out"; do
    case "$d" in
        "$hw_abs"/*) ;;
        *) echo "rebuild_board_psfree.sh: directory must be inside $hw: $d" >&2; exit 1 ;;
    esac
    if [[ -e "$d" ]]; then
        echo "rebuild_board_psfree.sh: refusing to overwrite an existing directory: $d" >&2
        exit 1
    fi
done

# ---- tool resolution ------------------------------------------------------------------------
viv="$(rgbrn_resolve_vivado "$vivado_opt" rebuild_board_psfree.sh)" || exit 1
python="$(rgbrn_resolve_python)" || exit 1

log_dir="$repo_root/4_fpga/build"
log="$log_dir/psfree_${tag}_${stage}_$stamp.log"
case "$stage" in
    bd) marker="JTAG-BD-VALID" ;;
    prepare) marker="JTAG-BOARD-PREPARED" ;;
    synth) marker="JTAG-BOARD-SYNTHESIZED" ;;
    route) marker="JTAG-BOARD-DONE" ;;
esac
tcl_args=(-stage "$stage" -variant "$variant" -weights "$weights_arg" -ce-mhz "$ce_mhz" -jobs "$jobs"
          -project "$project" -out "$out")

echo
if [[ "$dry" -eq 1 ]]; then
    echo "== PS-free ZCU102 board build: DRY RUN (nothing is started or created) =="
else
    echo "== PS-free ZCU102 board build =="
fi
shown=""
for a in "${tcl_args[@]}"; do
    case "$a" in *[[:space:]]*) shown+=" '$a'" ;; *) shown+=" $a" ;; esac
done
echo "  script    : $tcl_name"
echo "  stage     : $stage   variant: $variant   weights: $weights_arg   CE: $ce_mhz MHz   jobs: $jobs"
echo "  project   : $project"
echo "  output    : $out"
echo "  log       : $log"
echo "  CF_PYTHON : ${python:-<not found - set RGBRN_PYTHON or CF_PYTHON>}"
echo "  marker    : $marker"
echo "  work dir  : $log_dir   (vivado.log, vivado.jou)"
echo "  command   :"
echo "    '${viv:-<vivado: not found - pass -v>}' -mode batch -notrace -source '$tcl' -tclargs$shown"
if [[ "$stage" == "synth" || "$stage" == "route" ]]; then
    echo "  note      : synthesis of the receiver needs the AMD Viterbi IP licence (viterbi_v7_0)."
fi
if [[ "$mixed" -eq 1 && ( "$stage" == "synth" || "$stage" == "route" ) ]]; then
    echo "  note      : recorded run of this mixed-weight flow: PASS on the board, setup timing at 200 MHz not met (WNS -0.172 ns)."
    echo "  note      : a second implementation of its opt_design checkpoint meets timing (WNS 0.000 ns, 6_experiments/timing_closure); check your reports."
fi
if [[ "$dry" -eq 1 ]]; then
    [[ -n "$viv" ]] || echo "WARNING: Vivado was not found; a real run needs -v or \$VIVADO." >&2
    [[ -n "$python" ]] || echo "WARNING: No Python found; a real run needs \$RGBRN_PYTHON or \$CF_PYTHON." >&2
    exit 0
fi

[[ -n "$viv" ]] || { echo "rebuild_board_psfree.sh: Vivado 2025.2 not found; set VIVADO or pass -v" >&2; exit 1; }
[[ -n "$python" ]] || { echo "rebuild_board_psfree.sh: no Python found; set RGBRN_PYTHON or CF_PYTHON to a Python 3.11+ interpreter" >&2; exit 1; }
rgbrn_check_python "$python" \
    || { echo "rebuild_board_psfree.sh: Python 3.11 or newer is required: $python" >&2; exit 1; }

rgbrn_check_vivado_folder "$log_dir" || exit 1
mkdir -p "$log_dir"
export CF_PYTHON="$python"
set +e
# Vivado runs in the build folder: vivado.log, vivado.jou and .Xil stay there
(cd "$log_dir" && "$viv" -mode batch -notrace -source "$tcl" -tclargs "${tcl_args[@]}") 2>&1 | tee "$log"
status="${PIPESTATUS[0]}"
set -e
if rgbrn_marker "$log" 'BUILD-FAIL'; then
    echo "build failed (BUILD-FAIL in the log); see $log and $out/build_log.txt" >&2
    exit 1
fi
if ! rgbrn_marker "$log" "$marker"; then
    echo "stage '$stage' did not reach marker '$marker' (Vivado exit $status); see $log" >&2
    exit 1
fi
if [[ "$status" -ne 0 ]]; then
    # Vivado counts handled ERROR messages (IP generation retries) in its batch exit code;
    # the completion marker is authoritative, as in rebuild_board.sh.
    echo "WARNING: Vivado returned exit code $status after '$marker' (handled messages inside the flow); continuing" >&2
fi
echo "Stage '$stage' OK ($marker)"

problems=0
if [[ "$stage" == "route" ]]; then
    bit="$out/zcu102_jtag_$variant.bit"
    if [[ -f "$bit" ]]; then
        echo "  bitstream : $bit"
        echo "  SHA-256   : $("$python" -B -c 'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())' "$bit")"
    else
        echo "ERROR: bitstream not found: $bit" >&2
        problems=1
    fi
    if ! "$python" -B "$script_dir/extract_impl_numbers.py" "$out" --out "$out/impl_numbers.csv" \
        --summary "$out/impl_summary.csv" --label "jtag_${tag}_${ce_mhz}"; then
        echo "ERROR: extract_impl_numbers.py failed: no impl_numbers.csv / impl_summary.csv" >&2
        problems=1
    fi
fi

echo
echo "== PS-free board build finished (no sign-off; check timing in the reports) =="
echo "  output : $out"
echo "  program the board with the board harness in 5_board/ (JTAG cable serial: \$RGBRN_JTAG_SERIAL)."
if [[ "$problems" -ne 0 ]]; then
    echo "rebuild_board_psfree.sh: the Vivado run reached $marker, but see the errors above; log: $log" >&2
    exit 1
fi
