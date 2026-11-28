"""Versioned initial-FFT-window guard for new, isolated system backends only.

The guard rejects a mathematically negative initial history index.  It does not
initialize memory, replace unknown samples, or alter channel estimation.  The
testbench independently stops on unknown valid FFT/LTF data before DPI conversion.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

GUARD_ID = "initial_fft_history_window_v2"
ORIGINAL_SYNC_SHA256 = "4ed48ee4d58ab4051bcb8de039790f300debc6ec371921caf884df39fdea17f9"

ORIGINAL_TRANSITION = """                    if(phase_out_neg[5] == 0)  // E.g. 131/16 = 8.1875 -> 8, -138/16 = -8.625 -> -9
                        ltf_phase_offset_int <= {{6{phase_out_neg[15]}}, phase_out_neg[15:6]};
                    else  // E.g. -131/16 = -8.1875 -> -8, 138/16 = 8.625 -> 9
                        ltf_phase_offset_int <= ~phase_offset_neg + 1;
                    state <= S_FFT;
                    long_preamble_detected <= 1;
                    in_raddr <= (addr1+NUM_ADD_SP_TO_SKIP) - 32;
                    num_input_consumed <= (addr1+NUM_ADD_SP_TO_SKIP) - 32;
"""

REJECT_TRANSITION = """                    // V2: reject an initial FFT window preceding available history.
                    if (addr1 < (32 - NUM_ADD_SP_TO_SKIP)) begin
                        state <= S_IDLE;
                        long_preamble_detected <= 0;
                        fft_start <= 0;
                        fft_loading <= 0;
                        raw_stb <= 0;
                        fft_din_data_tlast <= 0;
                        sample_out_strobe <= 0;
                    end else begin
"""

MONITOR = r'''
// Read-only four-state checks; never coerce or replace receiver data.
integer window_guard_rejections = 0, window_guard_accepts = 0;
integer window_guard_fft_inputs = 0, window_guard_fft_outputs = 0;
integer window_guard_ltf_inputs = 0;
integer window_guard_trace = 0;
initial begin
    if ($value$plusargs("WINDOW_GUARD_TRACE=%d", window_guard_trace)) begin end
    $display("SYSTEM_WINDOW_GUARD initial_fft_history_window_v2 FOUR_STATE_CHECKS 1");
end
always @(posedge clock) begin
    if (dot11_inst.sync_long_inst.reset === 1'b0 && dot11_inst.sync_long_inst.enable === 1'b1) begin
        if (dot11_inst.sync_long_inst.state == 3 &&
            dot11_inst.sync_long_inst.num_sample >= 64 + dot11_inst.sync_long_inst.addr1 + 8 + dot11_inst.sync_long_inst.fft_win_shift + 3 - dot11_inst.sync_long_inst.NUM_ADD_SP_TO_SKIP &&
            dot11_inst.sync_long_inst.phase_out_stb === 1'b1) begin
            if ((^dot11_inst.sync_long_inst.addr1) === 1'bx)
                $fatal(1, "WINDOW_GUARD_UNKNOWN_ADDRESS iq_count=%0d", iq_count);
            if (dot11_inst.sync_long_inst.addr1 < (32 - dot11_inst.sync_long_inst.NUM_ADD_SP_TO_SKIP)) begin
                window_guard_rejections = window_guard_rejections + 1;
                $display("SYSTEM_WINDOW_GUARD_REJECT iq_count=%0d addr1=%0d time_ps=%0t", iq_count, dot11_inst.sync_long_inst.addr1, $time);
            end else begin
                window_guard_accepts = window_guard_accepts + 1;
                $display("SYSTEM_WINDOW_GUARD_ACCEPT iq_count=%0d addr1=%0d time_ps=%0t", iq_count, dot11_inst.sync_long_inst.addr1, $time);
            end
        end
    end
    if (dot11_inst.sync_long_inst.fft_resetn === 1'b1 &&
        dot11_inst.sync_long_inst.fft_in_stb === 1'b1 && dot11_inst.sync_long_inst.fft_ready === 1'b1) begin
        window_guard_fft_inputs = window_guard_fft_inputs + 1;
        if ((^{dot11_inst.sync_long_inst.fft_in_im_bitshift, dot11_inst.sync_long_inst.fft_in_re_bitshift}) === 1'bx)
            $fatal(1, "WINDOW_GUARD_UNKNOWN_FFT_INPUT iq_count=%0d time_ps=%0t", iq_count, $time);
        if (window_guard_trace != 0)
            $display("WINDOW_GUARD_TRACE FFT_IN %0d %0t %h %h", iq_count, $time, dot11_inst.sync_long_inst.fft_in_re_bitshift, dot11_inst.sync_long_inst.fft_in_im_bitshift);
    end
    if (dot11_inst.sync_long_inst.fft_resetn === 1'b1 && dot11_inst.sync_long_inst.fft_valid === 1'b1) begin
        window_guard_fft_outputs = window_guard_fft_outputs + 1;
        if ((^{dot11_inst.sync_long_inst.fft_out_im, dot11_inst.sync_long_inst.fft_out_re}) === 1'bx)
            $fatal(1, "WINDOW_GUARD_UNKNOWN_FFT_OUTPUT iq_count=%0d time_ps=%0t", iq_count, $time);
        if (window_guard_trace != 0)
            $display("WINDOW_GUARD_TRACE FFT_OUT %0d %0t %h %h", iq_count, $time, dot11_inst.sync_long_inst.fft_out_re, dot11_inst.sync_long_inst.fft_out_im);
    end
    if (dot11_inst.equalizer_inst.chan_est_inst.rst === 1'b0 &&
        dot11_inst.equalizer_inst.chan_est_inst.sample_in_strobe === 1'b1 &&
        (dot11_inst.equalizer_inst.chan_est_inst.state == 0 || dot11_inst.equalizer_inst.chan_est_inst.state == 1 || dot11_inst.equalizer_inst.chan_est_inst.state == 6)) begin
        window_guard_ltf_inputs = window_guard_ltf_inputs + 1;
        if ((^dot11_inst.equalizer_inst.chan_est_inst.sample_in) === 1'bx)
            $fatal(1, "WINDOW_GUARD_UNKNOWN_LTF_INPUT iq_count=%0d state=%0d time_ps=%0t", iq_count, dot11_inst.equalizer_inst.chan_est_inst.state, $time);
        if (window_guard_trace != 0)
            $display("WINDOW_GUARD_TRACE LTF_IN %0d %0t %0d %h", iq_count, $time, dot11_inst.equalizer_inst.chan_est_inst.state, dot11_inst.equalizer_inst.chan_est_inst.sample_in);
    end
end
'''

SUMMARY = '''        $display("SYSTEM_WINDOW_GUARD_COUNTS rejects=%0d accepts=%0d fft_inputs=%0d fft_outputs=%0d ltf_inputs=%0d unknowns=0", window_guard_rejections, window_guard_accepts, window_guard_fft_inputs, window_guard_fft_outputs, window_guard_ltf_inputs);
'''


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def patch_sync(source):
    if source.count(ORIGINAL_TRANSITION) != 1:
        raise ValueError("Unexpected initial FFT transition; refuse approximate patch")
    normal = "".join("    " + line if line.strip() else line for line in ORIGINAL_TRANSITION.splitlines(keepends=True))
    return source.replace(ORIGINAL_TRANSITION, REJECT_TRANSITION + normal + "                    end\n")


def instrument_tb(source):
    if "SYSTEM_WINDOW_GUARD" in source:
        raise ValueError("Testbench already instrumented")
    if source.count("endmodule") != 1 or source.count("        $finish;") != 1:
        raise ValueError("Unexpected receiver testbench boundaries")
    return source.replace("        $finish;", SUMMARY + "        $finish;").replace("endmodule", MONITOR + "\nendmodule")


def apply_guard(backend_dir):
    """Apply once, before compilation, and return the immutable JSON receipt."""
    out = Path(backend_dir).resolve()
    path = out / "backend.json"
    metadata = json.loads(path.read_text(encoding="utf-8"))
    if metadata.get("status") != "prepared" or (out / "compile").exists() or (out / "cases").exists():
        raise ValueError("Guard requires a newly prepared, never compiled/run backend")
    if (out / "backend.lock").exists() or (out / "window_guard.json").exists():
        raise ValueError("Backend busy or already guarded")
    for row in metadata["sources"]:
        p = Path(row["snapshot"]).resolve()
        if not p.is_relative_to(out) or sha(p) != row["snapshot_sha256"]:
            raise ValueError("Invalid or changed private backend snapshot")
    sync = out / "source/verilog/sync_long.v"
    tb = out / "source/verilog/dot11_tb.v"
    if sha(sync) != ORIGINAL_SYNC_SHA256:
        raise ValueError("Guard reviewed for a different original sync_long source")
    texts = {sync: patch_sync(sync.read_text(encoding="utf-8")),
             tb: instrument_tb(tb.read_text(encoding="utf-8"))}
    before = {p: sha(p) for p in texts}
    backup = out / "window_guard_originals"
    backup.mkdir(exist_ok=False)
    for p, text in texts.items():
        (backup / p.name).write_bytes(p.read_bytes())
        p.write_text(text, encoding="utf-8", newline="\n")
    patched = [{"path": str(p), "before_sha256": before[p], "after_sha256": sha(p),
                "original_copy": str(backup / p.name)} for p in texts]
    for row in metadata["sources"]:
        p = Path(row["snapshot"]).resolve()
        if p in texts:
            row["snapshot_sha256"] = sha(p)
            row["private_adaptation"] = True
    for row in metadata.get("dependencies", []):
        p = Path(row["used"]).resolve()
        if p in texts:
            row["sha256"] = sha(p)
    receipt = {"schema_version": 1, "guard_algorithm_id": GUARD_ID,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "guard_source": str(Path(__file__).resolve()), "guard_source_sha256": sha(__file__),
        "backend_dir": str(out), "patched_files": patched,
        "threshold": "addr1 < (32 - NUM_ADD_SP_TO_SKIP); current threshold 10",
        "rejection": "S_IDLE; clear detection/start/loading/raw/TLAST/output-valid; preserve existing counter and reset handling",
        "scope": "Initial missing-history rejection only. No RAM initialization, sample substitution, CE or decoder change.",
        "four_state_checks": ["FFT input on valid/ready", "FFT output on valid", "CE legacy/HT LTF input before DPI"],
        "comparison": "New V2 runs only; do not silently pool with previous receiver versions"}
    receipt_path = out / "window_guard.json"
    receipt_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    metadata["window_guard"] = {"receipt": str(receipt_path), "sha256": sha(receipt_path),
        "guard_algorithm_id": GUARD_ID, "guard_source_sha256": receipt["guard_source_sha256"]}
    metadata["configuration"]["receiver_window_guard"] = GUARD_ID
    metadata["configuration"]["four_state_fft_ltf_checks"] = True
    temp = path.with_suffix(".json.guard.tmp")
    temp.write_text(json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)
    return receipt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    print(json.dumps(apply_guard(args.backend_dir), indent=2))


if __name__ == "__main__":
    main()
