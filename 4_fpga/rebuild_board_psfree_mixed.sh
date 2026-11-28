#!/usr/bin/env bash
# PS-free ZCU102 board build with the TGn A-F mixture weights (Sec. VI-G):
# thin entry point of  rebuild_board_psfree.sh -m  (same options, see -h).
#
# Recorded builds of the mixed weights: the run of this flow of 2026-11-24 was verified on the board
# with setup timing at 200 MHz not met (WNS -0.172 ns); a second implementation of its opt_design
# checkpoint (6_experiments/timing_closure) meets all constraints (WNS 0.000 ns).  This wrapper runs
# the first flow only: read the timing report of your own build.
set -euo pipefail
exec bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/rebuild_board_psfree.sh" -m "$@"
