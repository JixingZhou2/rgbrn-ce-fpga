#!/usr/bin/env bash
# Rebuild the channel-first (CF2) channel-estimation core out of context (OOC)
# with AMD Vivado 2025.2.  Bash counterpart of rebuild_core.ps1.
#
# Default configuration of the paper core:
#   -interface stream -period 5 -profile 64
# The default stage is "route"; use rebuild_core_synth.sh for synthesis-only.
#
# Requirements:
#   * Vivado 2025.2: pass -v, set VIVADO (CF_VIVADO, HWAXI_VIVADO) or put vivado on PATH
#   * Python 3.11+: RGBRN_PYTHON, CF_PYTHON or HWAXI_PYTHON, else python3 / python on PATH
# Vivado runs in 4_fpga/build (git-ignored), so vivado.log, vivado.jou and the other files
# it writes into its working directory stay there.
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: rebuild_core.sh [-s prepare|synth|route] [-o OUT] [-p PARAMS] [-P PERIOD]
                       [-q PROFILE] [-v VIVADO] [-h]

  -s  stage: prepare, synth or route (default: route)
  -o  fresh output directory (default: 4_fpga/build/core_<stage>_<timestamp>)
  -p  directory with the six model parameter MEM files
      (default: hardware/openwifi-hw-cf2r2/ip/openofdm_rx/verilog/bnn_params = v6;
       use .../channel_first/model/params_v3 for the V3 checkpoint)
  -P  core clock period in ns (default 5.0 = 200 MHz)
  -q  bank profile: one count (default 64) or 15 comma separated counts
  -v  vivado launcher, install directory or its bin folder
      (default: $VIVADO, $CF_VIVADO, $HWAXI_VIVADO, then PATH)
  -h  this help

Environment:
  RGBRN_PYTHON / CF_PYTHON / HWAXI_PYTHON  Python 3.11+ (else python3 / python on PATH);
                                           handed to build.tcl as CF_PYTHON
EOF
}

stage="route"
out=""
params=""
period="5"
profile="64"
vivado_opt=""

while getopts ":s:o:p:P:q:v:h" opt; do
    case "$opt" in
        s) stage="$OPTARG" ;;
        o) out="$OPTARG" ;;
        p) params="$OPTARG" ;;
        P) period="$OPTARG" ;;
        q) profile="$OPTARG" ;;
        v) vivado_opt="$OPTARG" ;;
        h) usage; exit 0 ;;
        :) echo "rebuild_core.sh: -$OPTARG requires an argument" >&2; usage >&2; exit 2 ;;
        \?) echo "rebuild_core.sh: unknown option -$OPTARG" >&2; usage >&2; exit 2 ;;
    esac
done
shift $((OPTIND - 1))
if [[ $# -gt 0 ]]; then
    echo "rebuild_core.sh: unexpected argument: $1" >&2
    usage >&2
    exit 2
fi

case "$stage" in
    prepare|synth|route) ;;
    *) echo "rebuild_core.sh: stage must be prepare, synth or route" >&2; exit 2 ;;
esac
if [[ "$stage" == "prepare" ]]; then
    marker='CF-BUILD-PREPARED'
else
    marker='CF-BUILD-COMPLETED'
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$script_dir/.." && pwd)"
tcl="$repo_root/hardware/openwifi-hw-cf2r2/channel_first/scripts/build.tcl"
# shellcheck source=resolve_tools.sh
. "$script_dir/resolve_tools.sh"

if [[ ! -f "$tcl" ]]; then
    echo "rebuild_core.sh: missing $tcl" >&2
    exit 1
fi
python="$(rgbrn_resolve_python)" || exit 1
if [[ -z "$python" ]]; then
    echo "rebuild_core.sh: no Python found; set RGBRN_PYTHON or CF_PYTHON to a Python 3.11+ interpreter" >&2
    exit 1
fi
if ! rgbrn_check_python "$python"; then
    echo "rebuild_core.sh: Python 3.11 or newer is required: $python" >&2
    exit 1
fi
vivado="$(rgbrn_resolve_vivado "$vivado_opt" rebuild_core.sh)" || exit 1
if [[ -z "$vivado" ]]; then
    echo "rebuild_core.sh: Vivado 2025.2 not found; set VIVADO or pass -v" >&2
    exit 1
fi

if [[ -z "$out" ]]; then
    out="$repo_root/4_fpga/build/core_${stage}_$(date +%Y%m%d_%H%M%S)"
fi
out="$(rgbrn_abs "$out")"
if [[ -e "$out" ]]; then
    echo "rebuild_core.sh: output directory already exists: $out" >&2
    exit 1
fi

extra=()
if [[ -n "$params" ]]; then
    if [[ ! -d "$params" ]]; then
        echo "rebuild_core.sh: parameter directory not found: $params" >&2
        exit 1
    fi
    extra=(-params "$(rgbrn_abs "$params")")
fi

build_root="$repo_root/4_fpga/build"
rgbrn_check_vivado_folder "$build_root" || exit 1
mkdir -p "$build_root"
log="$build_root/$(basename "$out").log"

echo "== CE core OOC build =="
echo "   vivado : $vivado"
echo "   python : $python"
echo "   stage  : $stage"
echo "   out    : $out"
echo "   log    : $log"
echo

export CF_PYTHON="$python"
# Both Windows launchers hand the arguments to vivado.bat, where cmd.exe splits one at a comma: on Git Bash / MSYS /
# Cygwin the 15-value -q list is passed with ':' (build.tcl accepts ',' and ':')
case "${OSTYPE:-}" in msys*|cygwin*) profile="${profile//,/:}" ;; esac
set +e
# Vivado runs in the build folder: vivado.log, vivado.jou and .Xil stay there
(cd "$build_root" && "$vivado" -mode batch -notrace -source "$tcl" \
    -tclargs -interface stream -period "$period" -profile "$profile" \
    -stage "$stage" -out "$out" ${extra[@]+"${extra[@]}"}) 2>&1 | tee "$log"
status="${PIPESTATUS[0]}"
set -e

if [[ "$status" -ne 0 ]]; then
    echo "rebuild_core.sh: Vivado exited with $status; see $log" >&2
    exit "$status"
fi
if ! rgbrn_marker "$log" "$marker"; then
    echo "rebuild_core.sh: $marker marker missing; see $log" >&2
    exit 1
fi

echo
echo "== build finished: $out =="
if [[ -f "$out/build_result.json" ]]; then
    cat "$out/build_result.json"
fi
if [[ "$stage" != "prepare" ]]; then      # the prepare stage writes no report
    echo "reports: $out/reports"
fi
