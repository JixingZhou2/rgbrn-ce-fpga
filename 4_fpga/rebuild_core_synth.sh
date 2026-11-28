#!/usr/bin/env bash
# Fast synthesis-only check of the channel-first (CF2) CE core (Vivado 2025.2).
# Bash counterpart of rebuild_core_synth.ps1; forwards everything to
# rebuild_core.sh -s synth.
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$script_dir/rebuild_core.sh" -s synth "$@"
