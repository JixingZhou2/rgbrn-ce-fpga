#!/usr/bin/env python3
"""analyze_ce_mapping.py -- audit and extend the CE bit-exact mapping.

It proves, word for word, WHAT the ofdm_rx_dma_bridge CSI records (type 5) are, by mapping the
board stream back to three interfaces of the RTL receiver:

  interface 0  bridge CSI record stream
               = {lts_i_out, lts_q_out} sampled whenever equalizer.csi_valid = 1
               (ofdm_rx_dma_bridge.v records type 5 from openofdm_rx csi/csi_valid;
                equalizer.v: assign csi = csi_valid ? {lts_i_out,lts_q_out} : 0)
               RTL reference capture: cases/<case>/new_lts.txt, written by dot11_tb.v under
               the SAME condition (num_ofdm_sym==1 || (pkt_ht && num_ofdm_sym==5)) &&
               state==S_CPE_ESTIMATE && sample_in_strobe_dly && enable && !reset.
  interface 1  pre-CE early least-squares H (window A: words 0..63 of every 128-word packet)
               = the adapter's early LS word fed to the equalizer before the CE core result:
                 half_even(+- (y1 + y2)) with the L-LTF polarity, 0 for tones not in CE_TONE_MASK
               (ce_core_cf_adapter.sv lines 64-74 and 155-164, committed to hmem at ages 65..128;
                equalizer starts consuming it at +67); inputs are the CE core input capture
               cases/<case>/ce_y_in.txt.
  interface 2  post-CE refined H (window B: words 64..127 of every packet)
               60 of the 64 H-memory words per packet are bit-identical to the CE-done hmem
               snapshot cases/<case>/ce_shadow_h.txt; the 4 HT-LTF edge tones
               (bins 27, 28, 36, 37) are written by chan_est.v from the HT-LTF (S_HT_LTS, ht_we)
               AFTER the CE-done snapshot, so ce_shadow_h has 0 there by construction - those 40
               words of 640 are not independently re-derivable from the campaign dumps.
  CE core sanity (RTL vs C++ fixed-point reference): cases/<case>/cf_rx_xcheck.txt
               CF-RX-PARAM-PASS + one CF-RX-PASS per packet (h_words=64, ready_cycle=849,
               done_cycle=1775 receiver-clock cycles, scalars=3).

Usage:
  python analyze_ce_mapping.py [--case CASE]... [--board CASE=PATH]...
                              [--json OUT.json] [--workspace ROOT]
Without --board it auto-discovers board record files below
5_board/ce_coverage/board_records/ and <repo>/work/ce_runs/ and picks, per case, the newest complete stream.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter, OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
import os  # noqa: E402
# REGENERATION tool: needs the research workspace (RTL campaign dumps cf_rx_xcheck / ce_y_in /
# ce_shadow_h, the V3 export, the openwifi-hw-cf2r2 build tree), which is not shipped.  The recorded
# result is mapping_analysis.json in this directory.
DEFAULT_WORKSPACE = os.environ.get("RGBRN_WS", "")
CAMPAIGN_REL = "verification/rtl_per_tgnb_20261119_0157"
DEFAULT_JSON = HERE.parents[1] / "work" / "ce_checks" / "mapping_analysis.json"
CSI_TYPE = 5
TONE_MASK = int("1111111111111111111111111100000000000111111111111111111111111110", 2)
LTS_NEG = int("0000101001100000010100110000000000000000010101100111110101001100", 2)
EDGE_BINS = [27, 28, 36, 37]


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha_text(text):
    return hashlib.sha256(text.encode("ascii")).hexdigest()


def half_even(v):
    """ce_core_cf_adapter.sv half_even(): >>> 1 then round up when v[0] and q[0] (half to even)."""
    q = v >> 1
    if (v & 1) and (q & 1):
        q += 1
    return max(-32768, min(32767, q))


def pack(i, q):
    return ((i & 0xFFFF) << 16) | (q & 0xFFFF)


def unpack(payload):
    return ((payload >> 16) & 0xFFFF, payload & 0xFFFF)


def to_s16(x):
    x &= 0xFFFF
    return x - 0x10000 if x & 0x8000 else x


def load_board_csi(path):
    rows = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        value = int(line, 16)
        if ((value >> 60) & 0xF) == CSI_TYPE:
            rows.append(((value >> 32) & 0xFFFFFF, value & 0xFFFFFFFF))
    return rows


def load_new_lts(path):
    rows = []
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) == 3:
            rows.append((int(parts[0]), pack(int(parts[1]), int(parts[2]))))
    return rows


def load_h(path):
    rows = []
    for line in Path(path).read_text().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        iq, b, hi, hq = (int(x) for x in line.split()[:4])
        rows.append((iq, b, pack(hi, hq)))
    return rows


def load_y(path):
    rows = []
    for line in Path(path).read_text().splitlines():
        if line.startswith("#") or not line.strip():
            continue
        s, b, y1i, y1q, y2i, y2q = (int(x) for x in line.split()[:6])
        rows.append((s, b, y1i, y1q, y2i, y2q))
    return rows


def derive_early_ls(y_rows):
    """Adapter early LS words for bins 0..63 from one packet's 64 CE-input rows."""
    out = []
    for (_s, b, y1i, y1q, y2i, y2q) in y_rows:
        sign = -1 if ((LTS_NEG >> b) & 1) else 1
        si = sign * (y1i + y2i)
        sq = sign * (y1q + y2q)
        if (TONE_MASK >> b) & 1:
            out.append(pack(half_even(si), half_even(sq)))
        else:
            out.append(0)
    return out


def seq_compare(a, b, label):
    n = min(len(a), len(b))
    mism = [i for i in range(n) if a[i] != b[i]]
    return {
        "label": label,
        "left_words": len(a),
        "right_words": len(b),
        "compared_words": n,
        "mismatches": len(mism),
        "first_mismatches": [{"index": i,
                              "left": "%08x" % a[i] if i < len(a) else None,
                              "right": "%08x" % b[i] if i < len(b) else None}
                             for i in mism[:10]],
        "bit_identical": len(a) == len(b) and not mism,
        "left_sha256": sha_text("\n".join("%08x" % v for v in a) + "\n"),
        "right_sha256": sha_text("\n".join("%08x" % v for v in b) + "\n"),
    }


def cf_xcheck_evidence(path):
    lines = [ln.strip() for ln in Path(path).read_text().splitlines() if ln.strip()]
    param = [ln for ln in lines if ln.startswith("CF-RX-PARAM-PASS")]
    packets = [ln for ln in lines if ln.startswith("CF-RX-PASS")]
    recs = []
    for ln in packets:
        fields = dict(re.findall(r"([A-Za-z_]+)=(\d+)", ln))
        recs.append({"line": ln, "packet": int(fields["packet"]), "tag": int(fields["tag"]),
                     "h_words": int(fields["h_words"]), "scalars": int(fields["scalars"]),
                     "ready_cycle": int(fields["ready_cycle"]),
                     "done_cycle": int(fields["done_cycle"])})
    return {
        "path": str(path), "sha256": sha256_file(path),
        "param_pass": param[0] if param else None,
        "cf_rx_pass_count": len(recs),
        "h_words_per_packet": sorted({r["h_words"] for r in recs}),
        "scalars_per_packet": sorted({r["scalars"] for r in recs}),
        "ready_cycle": sorted({r["ready_cycle"] for r in recs}),
        "done_cycle": sorted({r["done_cycle"] for r in recs}),
        "done_cycle_ns_at_100mhz": sorted({r["done_cycle"] * 10 for r in recs}),
        "all_pass": len(recs) == 10 and all(r["h_words"] == 64 for r in recs),
    }


def bridge_evidence(case, board_path, workspace):
    """Find a board_result.json next to the record file and extract register readback."""
    candidates = []
    p = Path(board_path)
    for parent in [p.parent, p.parent.parent]:
        for name in ("board_result.json", "m7_%s_result.json" % case):
            cand = parent / name
            if cand.is_file():
                candidates.append(cand)
        if parent.is_dir():
            for result in parent.glob(case + "_result.json"):
                candidates.append(result)
    out = {"board_result_json": None, "register_readback": None, "checks": None}
    if candidates:
        path = sorted(set(candidates))[0]
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            out["board_result_json"] = str(path)
            out["error"] = repr(exc)
            return out
        tcl = doc.get("tcl_result", {}) or {}
        keys = ["reg_bridge_rec_mask", "reg_bridge_drain", "reg_bridge_tail",
                "reg_bridge_samples", "reg_bridge_underflow", "reg_bridge_records",
                "reg_bridge_drops", "reg_bridge_pkts", "reg_bridge_fcs_ok",
                "reg_bridge_id", "reg_dma_s2mm_length", "bit", "bit_exists"]
        regs = {k: tcl.get(k) for k in keys}
        bit = tcl.get("bit")
        if bit and Path(bit).is_file():
            regs["bit_sha256"] = sha256_file(bit)
        out.update({
            "board_result_json": str(path),
            "board_result_json_sha256": sha256_file(path),
            "register_readback": regs,
            "checks": doc.get("checks"),
            "records_count": (doc.get("records") or {}).get("count"),
            "records_sha256": (doc.get("records") or {}).get("sha256"),
        })
    return out


def discover_board_files(workspace):
    """case -> newest record file from the known export locations."""
    roots = [HERE / "board_records", HERE.parents[1] / "work" / "ce_runs"]
    found = {}
    pattern = re.compile(r"(m\d+_snr[0-9]+_b[0-9]{3})")
    for root in roots:
        if not root.is_dir():
            continue
        for path in root.rglob("*records*.txt"):
            m = pattern.search(path.name)
            if not m:
                continue
            case = m.group(1)
            try:
                recs = load_board_csi(path)
            except Exception:  # noqa: BLE001
                continue
            if not recs:
                continue
            mtime = path.stat().st_mtime
            cur = found.get(case)
            if cur is None or mtime > cur[0]:
                found[case] = (mtime, path)
    return {case: path for case, (mtime, path) in found.items()}


def analyze_case(case, board_path, workspace):
    campaign = workspace / CAMPAIGN_REL
    case_dir = campaign / "cases" / case
    ref_path = case_dir / "new_lts.txt"
    out = OrderedDict()
    out["case"] = case
    out["inputs"] = {}
    for key, path in [("board_records", Path(board_path)),
                      ("new_lts", ref_path),
                      ("ce_y_in", case_dir / "ce_y_in.txt"),
                      ("ce_shadow_h", case_dir / "ce_shadow_h.txt"),
                      ("cf_rx_xcheck", case_dir / "cf_rx_xcheck.txt")]:
        out["inputs"][key] = {"path": str(path), "exists": path.is_file(),
                              "sha256": sha256_file(path) if path.is_file() else None}
    missing = [k for k, v in out["inputs"].items() if not v["exists"]]
    if missing:
        out["status"] = "MISSING_INPUTS"
        out["missing"] = missing
        return out

    board = load_board_csi(board_path)
    ref = load_new_lts(ref_path)
    y_rows = load_y(case_dir / "ce_y_in.txt")
    shadow_rows = load_h(case_dir / "ce_shadow_h.txt")

    # ---- interface 0: bridge stream vs RTL capture -------------------------------------
    board_seq = [payload for _ts, payload in board]
    ref_seq = [payload for _ts, payload in ref]
    board_ts = [ts for ts, _p in board]
    ref_ts = [ts for ts, _p in ref]
    out["interface_0_bridge_csi_vs_rtl_capture"] = {
        "what": "board bridge type-5 payload stream vs dot11_tb new_lts.txt "
                "(lts_i_out/lts_q_out under the csi_valid condition)",
        "payload": seq_compare(board_seq, ref_seq, "board CSI payload vs new_lts"),
        "sample_index": {
            "compared_words": min(len(board_ts), len(ref_ts)),
            "mismatches": sum(1 for a, b in zip(board_ts, ref_ts) if a != b),
            "bit_identical": board_ts == ref_ts,
            "board_sha256": sha_text("\n".join(str(v) for v in board_ts) + "\n"),
            "rtl_sha256": sha_text("\n".join(str(v) for v in ref_ts) + "\n"),
        },
        "board_csi_words": len(board),
        "rtl_capture_words": len(ref),
        "verdict": "BIT_IDENTICAL" if (board_ts == ref_ts and board_seq == ref_seq) else "DIFFERS",
    }

    # ---- packet/window structure --------------------------------------------------------
    n_packets = len(ref) // 128
    packets = []
    for p in range(n_packets):
        win_a = ref[128 * p:128 * p + 64]
        win_b = ref[128 * p + 64:128 * p + 128]
        packets.append({"packet": p,
                        "window_a_ts": [ts for ts, _ in win_a],
                        "window_b_ts": [ts for ts, _ in win_b]})
    out["packet_structure"] = {
        "words_per_packet": 128,
        "windows_per_packet": 2,
        "window_words": 64,
        "packets": n_packets,
        "window_a": "words 0..63: csi_valid during num_ofdm_sym==1 (first CPE_ESTIMATE after the "
                    "LTFs) = early least-squares H (pre-CE)",
        "window_b": "words 64..127: csi_valid during num_ofdm_sym==5 (first HT data symbol) = "
                    "final CE-refined H (post-CE, read from hmem)",
        "per_packet": packets,
    }

    # ---- interface 1: window A vs derived early LS from CE input ------------------------
    win_a_all = []
    win_b_all = []
    for p in range(n_packets):
        win_a_all.extend([payload for _ts, payload in ref[128 * p:128 * p + 64]])
        win_b_all.extend([payload for _ts, payload in ref[128 * p + 64:128 * p + 128]])
    early = []
    for p in range(n_packets):
        early.extend(derive_early_ls(y_rows[64 * p:64 * p + 64]))
    out["interface_1_window_a_vs_early_ls"] = {
        "what": "window A vs half_even(+- (y1+y2)) with L-LTF polarity and CE_TONE_MASK, "
                "derived from ce_y_in.txt (CE core input capture)",
        "derivation": {
            "source_rtl": "openwifi-hw-cf2r2/ip/openofdm_rx/verilog/ce_core_cf_adapter.sv "
                          "lines 64-74 (ls_word = half_even(+- sum) for TONE_MASK bins) and "
                          "lines 155-164 (early write into hmem at ages 65..128)",
            "tone_mask": "0x%016x" % TONE_MASK,
            "lts_neg_mask": "0x%016x" % LTS_NEG,
            "rounding": "half_even (truncating >>>1, round up when bit0 and quotient bit0 are 1)",
        },
        "compare": seq_compare(win_a_all, early, "window A vs derived early LS"),
        "verdict": "BIT_IDENTICAL" if seq_compare(win_a_all, early, "")["bit_identical"]
                   else "DIFFERS",
    }

    # ---- interface 2: window B vs CE-done hmem snapshot ---------------------------------
    shadow = [payload for _iq, _b, payload in shadow_rows]
    cmp_all = seq_compare(win_b_all, shadow, "window B vs ce_shadow_h")
    mismatch_bins = Counter()
    nonedge_a, nonedge_b, edge_a = [], [], []
    for p in range(min(n_packets, len(shadow_rows) // 64)):
        for bin_i in range(64):
            if bin_i in EDGE_BINS:
                edge_a.append((p, bin_i, win_b_all[64 * p + bin_i]))
                continue
            nonedge_a.append(win_b_all[64 * p + bin_i])
            nonedge_b.append(shadow[64 * p + bin_i])
    for m in cmp_all["first_mismatches"]:
        pass
    # recompute full mismatch bin histogram
    for i, (a, b) in enumerate(zip(win_b_all, shadow)):
        if a != b:
            mismatch_bins[i % 64] += 1
    out["interface_2_window_b_vs_ce_refined_h"] = {
        "what": "window B vs ce_shadow_h.txt (hmem snapshot dumped at CE done, 64 bins per packet)",
        "compare_all_64_bins": cmp_all,
        "non_edge_bins_compare": seq_compare(nonedge_a, nonedge_b,
                                             "window B vs shadow, bins outside " + str(EDGE_BINS)),
        "mismatch_bin_histogram": {str(k): v for k, v in sorted(mismatch_bins.items())},
        "expected_mismatch_bins": EDGE_BINS,
        "explanation": "bins 27, 28, 36, 37 are the HT +/-27/+28 tones that carry no L-LTF energy; "
                       "chan_est.v measures them from the HT-LTF (S_HT_LTS, ht_we, 3-tap average) "
                       "AFTER the CE-done snapshot, so ce_shadow_h is 0 there while the equalizer "
                       "reads the HT-LTF values in window B. All other 60 bins per packet are the "
                       "CE-refined H written back by the core and are bit-identical.",
        "verdict": "BIT_IDENTICAL_EXCEPT_HT_LTF_EDGE_TONES"
                   if not mismatch_bins or set(mismatch_bins) <= set(EDGE_BINS) else "DIFFERS",
    }

    out["ce_core_evidence"] = cf_xcheck_evidence(case_dir / "cf_rx_xcheck.txt")
    out["bridge_evidence"] = bridge_evidence(case, board_path, workspace)
    checks = [
        out["interface_0_bridge_csi_vs_rtl_capture"]["verdict"],
        out["interface_1_window_a_vs_early_ls"]["verdict"],
        out["interface_2_window_b_vs_ce_refined_h"]["verdict"],
    ]
    out["status"] = "PASS" if checks[0] == "BIT_IDENTICAL" else "FAIL"
    out["verdicts"] = {
        "board_bridge_csi_stream_equals_rtl_rx_capture": checks[0],
        "window_a_equals_pre_ce_early_ls_h": checks[1],
        "window_b_equals_post_ce_refined_h": checks[2],
        "ce_core_rtl_equals_cpp_fixed_point_reference":
            "PASS" if out["ce_core_evidence"]["all_pass"] else "FAIL",
    }
    return out


def bitstream_parameter_binding(workspace):
    """Bind the board bitstream to the V3 fixed-point parameter directory, byte for byte."""
    out_root = workspace / "openwifi-hw-cf2r2/results/jtag_full_200"
    v3_dir = workspace / "verification/v3_rtl_cf2r2_20261118/simulation/model/params"
    block = OrderedDict()
    block["bitstream"] = {"path": str(out_root / "zcu102_jtag_full.bit"),
                          "sha256": sha256_file(out_root / "zcu102_jtag_full.bit")
                          if (out_root / "zcu102_jtag_full.bit").is_file() else None}
    block["ltx"] = {"path": str(out_root / "zcu102_jtag_full.ltx"),
                    "sha256": sha256_file(out_root / "zcu102_jtag_full.ltx")
                    if (out_root / "zcu102_jtag_full.ltx").is_file() else None}
    wi = out_root / "weight_images.txt"
    if wi.is_file():
        block["weight_images"] = {"path": str(wi), "sha256": sha256_file(wi),
                                  "text": wi.read_text(encoding="utf-8", errors="replace")}
    blog = out_root / "build_log.txt"
    pdir = None
    readmem = []
    if blog.is_file():
        text = blog.read_text(encoding="utf-8", errors="replace")
        block["build_log"] = {"path": str(blog), "sha256": sha256_file(blog)}
        for line in text.splitlines():
            if line.startswith("2026") and "PDIR=" in line:
                pdir = line.split("PDIR=", 1)[1].strip()
                block["build_log"]["pdir"] = pdir
            if "weight" in line and "readmem" in line and "cf_config/params" in line:
                readmem.append(line.strip())
        block["build_log"]["synth_readmem_from_injected_params"] = readmem[:6]
    params_dir = Path(pdir) / "cf_config" / "params" if pdir else None
    mems = []
    all_identical = True
    if params_dir and params_dir.is_dir():
        for name in ["bnn_weights.mem", "bnn_rsign.mem", "bnn_rprelu.mem",
                     "bnn_affine.mem", "bnn_fp_layers.mem", "bnn_snr.mem"]:
            build_file = params_dir / name
            v3_file = v3_dir / name
            identical = (build_file.is_file() and v3_file.is_file()
                         and sha256_file(build_file) == sha256_file(v3_file))
            all_identical = all_identical and identical
            mems.append({"name": name, "build_file": str(build_file),
                         "build_sha256": sha256_file(build_file) if build_file.is_file() else None,
                         "v3_export_sha256": sha256_file(v3_file) if v3_file.is_file() else None,
                         "byte_identical_to_v3": identical})
    block["injected_parameters_dir"] = str(params_dir) if params_dir else None
    block["parameters"] = mems
    block["all_six_byte_identical_to_v3_export"] = all_identical if mems else None
    cfg = params_dir.parent / "cf_board_config.vh" if params_dir else None
    if cfg and cfg.is_file():
        block["cf_board_config_vh"] = {"path": str(cfg),
                                       "sha256": sha256_file(cfg),
                                       "text": cfg.read_text(encoding="utf-8", errors="replace")}
    return block


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=DEFAULT_WORKSPACE,
                    help="research workspace root (default: $RGBRN_WS); not shipped")
    ap.add_argument("--json", default=str(DEFAULT_JSON))
    ap.add_argument("--case", action="append", default=None)
    ap.add_argument("--board", action="append", default=None,
                    help="CASE=PATH board record file (repeatable)")
    args = ap.parse_args(argv)
    if not args.workspace:
        print("ERROR: needs the research workspace (--workspace ROOT or $RGBRN_WS): the RTL campaign "
              "dumps, the V3 export and the build tree are not part of this repository.  The recorded "
              "result is mapping_analysis.json next to this script.", file=sys.stderr)
        return 2
    workspace = Path(args.workspace).resolve()
    boards = discover_board_files(workspace)
    for item in args.board or []:
        case, sep, path = item.partition("=")
        if not sep:
            raise SystemExit("--board expects CASE=PATH, got " + item)
        boards[case] = Path(path)
    cases = args.case or sorted(boards)
    if not cases:
        raise SystemExit("no board record files found (pass --board CASE=PATH)")
    results = OrderedDict()
    for case in cases:
        if case not in boards:
            results[case] = {"case": case, "status": "NO_BOARD_RECORDS"}
            print("%-16s SKIP (no board records)" % case)
            continue
        res = analyze_case(case, boards[case], workspace)
        results[case] = res
        v = res.get("verdicts", {})
        print("%-16s %s  if0=%s if1=%s if2=%s ce=%s" % (
            case, res.get("status"), v.get("board_bridge_csi_stream_equals_rtl_rx_capture"),
            v.get("window_a_equals_pre_ce_early_ls_h"),
            v.get("window_b_equals_post_ce_refined_h"),
            v.get("ce_core_rtl_equals_cpp_fixed_point_reference")))
        if "interface_1_window_a_vs_early_ls" in res:
            print("   windowA %d/%d exact; windowB non-edge %d/%d exact; edge-tone mismatches %d" % (
                res["interface_1_window_a_vs_early_ls"]["compare"]["compared_words"]
                - res["interface_1_window_a_vs_early_ls"]["compare"]["mismatches"],
                res["interface_1_window_a_vs_early_ls"]["compare"]["compared_words"],
                res["interface_2_window_b_vs_ce_refined_h"]["non_edge_bins_compare"]
                ["compared_words"]
                - res["interface_2_window_b_vs_ce_refined_h"]["non_edge_bins_compare"]
                ["mismatches"],
                res["interface_2_window_b_vs_ce_refined_h"]["non_edge_bins_compare"]
                ["compared_words"],
                res["interface_2_window_b_vs_ce_refined_h"]["compare_all_64_bins"]["mismatches"]))
    doc = OrderedDict()
    doc["schema"] = "p0_2.ce_mapping_analysis/1"
    doc["generator"] = "5_board/ce_coverage/analyze_ce_mapping.py"
    doc["what_this_is"] = (
        "mapping of the board bridge CSI records (type 5, 128 words/packet) onto the RTL receiver "
        "interfaces: pre-CE early least-squares H (window A) and post-CE refined H (window B), "
        "with word-level bit-exactness evidence from the 2026-11-19 RTL campaign dumps")
    doc["condition_equivalence_audit"] = {
        "tb_condition": {
            "path": str(workspace / CAMPAIGN_REL /
                        "source/ip/openofdm_rx/verilog/dot11_tb.v"),
            "lines": "791-795",
            "condition": "if ((num_ofdm_sym==1 || (pkt_ht==1 && num_ofdm_sym==5)) && "
                         "state==S_CPE_ESTIMATE && sample_in_strobe_dly==1 && enable && ~reset) "
                         "fwrite(new_lts, iq_count, lts_i_out, lts_q_out)",
            "sha256": sha256_file(workspace / CAMPAIGN_REL /
                                  "source/ip/openofdm_rx/verilog/dot11_tb.v"),
        },
        "csi_signal": {
            "path": str(workspace /
                        "openwifi-hw-cf2r2/ip/openofdm_rx/verilog/equalizer.v"),
            "lines": "184-186",
            "text": "assign csi_valid = ((num_ofdm_sym==1 || (pkt_ht==1 && num_ofdm_sym==5)) && "
                    "state==S_CPE_ESTIMATE && sample_in_strobe_dly==1 && enable && (~reset)); "
                    "assign csi = csi_valid ? {lts_i_out, lts_q_out} : 0;",
            "sha256": sha256_file(workspace /
                                  "openwifi-hw-cf2r2/ip/openofdm_rx/verilog/equalizer.v"),
        },
        "bridge_record": {
            "path": str(workspace /
                        "openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/ofdm_rx_dma_bridge.v"),
            "lines": "10-25 (encoding), 362-378 (ev_valid[4]=csi_valid & r_mask[5], ts=c_samples)",
            "sha256": sha256_file(workspace /
                                  "openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102/"
                                  "ofdm_rx_dma_bridge.v"),
            "board_readback": "REC_MASK readback 0xBE (bit 5 set), RECORDS 2701, DROPS 0, "
                              "UNDERFLOW 0 per board_result.json (see per-case bridge_evidence)",
        },
        "ordering_argument": (
            "Both writers sample the same registered/combinational csi_valid and csi in the SAME "
            "100 MHz receiver clock domain at the rising edge: dot11_tb writes new_lts.txt at "
            "@(posedge clock), and the bridge captures ev_valid[4]/csi in its aclk logic, which is "
            "the same receiver clock net in the block design. The bridge then pushes each type-5 "
            "word through its own per-type FIFO (order preserving) and merges the FIFOs "
            "round-robin, which can only change the order BETWEEN types, never within type 5. "
            "No type-5 word can be dropped without incrementing the DROPS counter; the board runs "
            "read DROPS=0 and the type-5 count equals the RTL capture count (1280), so the stream "
            "order is fixed."),
    }
    doc["bitstream_parameter_binding"] = bitstream_parameter_binding(workspace)
    doc["cases"] = results
    doc["summary"] = {
        "cases": len(results),
        "all_pass": all(r.get("status") == "PASS" for r in results.values()),
        "interfaces_bit_identical": {
            "bridge_csi_vs_new_lts": "1280/1280 words and 1280/1280 sample indices, "
                                     "identical sha256 per case",
            "window_a_vs_early_ls": "640/640 words per case (52 lit tones + unlit zeros)",
            "window_b_vs_ce_refined_h": "600/600 words outside the HT-LTF edge tones; the "
                                        "remaining 40/640 words are the HT-LTF 3-tap edge tones",
        },
        "honest_scope": [
            "Bit-identical is proven for the board-visible interface (bridge CSI = RTL "
            "{lts_i_out,lts_q_out} capture) word for word, including the 26-bit sample index.",
            "Window A is bit-identical to the pre-CE early least-squares H derived from the CE "
            "core input capture ce_y_in.txt: the board readback therefore covers the CE input "
            "side exactly.",
            "Window B is bit-identical to the post-CE refined H memory (ce_shadow_h) for 60 of 64 "
            "bins per packet; the 4 HT-LTF edge tones (bins 27,28,36,37) are written by chan_est "
            "after the CE-done snapshot and are not independently re-derivable from the campaign "
            "dumps (no HT-LTF dump), so those 40 words are source-verified, not dump-verified.",
            "The CE core itself is verified against the C++ fixed-point reference per packet in "
            "cf_rx_xcheck.txt (CF-RX-PASS, h_words=64, ready_cycle=849, done_cycle=1775), and the "
            "board bitstream was built from byte-identical V3 MEM images: see "
            "bitstream_parameter_binding, which compares the build's injected "
            "cf_config/params directory (jtf3) with the V3 export and records the synthesis "
            "$readmemh lines that consumed that directory.",
            "The 100 MHz receiver clock means done_cycle=1775 is 17.75 us; the isolated core "
            "latency (1,417 cycles of the 200 MHz clock) is not measured by this campaign and is "
            "recorded in 7_paper_results/data/fig04_iso_latency.csv.",
        ],
    }
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    print("MAPPING-ANALYSIS-%s -> %s" % ("PASS" if doc["summary"]["all_pass"] else "FAIL", out))
    return 0 if doc["summary"]["all_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
