#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
set -euo pipefail
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/resolve_tools.sh"

vivado_option=""
dry_run=false
args=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        -w|-s|-o|-v)
            if [[ $# -lt 2 ]]; then echo "rebuild_board.sh: $1 needs a value" >&2; exit 2; fi
            case "$1" in
                -w) args+=(--weights "$2") ;;
                -s) args+=(--stage "$2") ;;
                -o) args+=(--out "$(rgbrn_abs "$2")") ;;
                -v) vivado_option="$2" ;;
            esac
            shift 2 ;;
        --reuse-prepared) args+=(--reuse-prepared); shift ;;
        -n|--dry-run) args+=(--dry-run); dry_run=true; shift ;;
        -h|--help)
            echo 'Usage: rebuild_board.sh [-w v3|mixed] [-s prepare|synth|route] [-o OUT] [-v VIVADO] [-n] [--reuse-prepared]'
            exit 0 ;;
        *) echo "rebuild_board.sh: unknown argument $1" >&2; exit 2 ;;
    esac
done

python="$(rgbrn_resolve_python)"
if [[ -z "$python" ]] || ! rgbrn_check_python "$python"; then
    echo 'Python 3.11 or newer is required. Set RGBRN_PYTHON or add Python to PATH.' >&2
    exit 1
fi
vivado="$(rgbrn_resolve_vivado "$vivado_option" rebuild_board.sh)"
case "${OSTYPE:-}" in
    msys*|cygwin*)
        if [[ "$vivado" == */vivado && -f "$vivado.bat" ]]; then vivado="$vivado.bat"; fi ;;
esac
if [[ -n "$vivado" ]]; then
    args+=(--vivado "$vivado")
elif ! $dry_run; then
    echo 'Vivado 2025.2 was not found. Pass -v or set VIVADO.' >&2
    exit 1
fi
exec "$python" -B "$script_dir/rebuild_board.py" "${args[@]}"
