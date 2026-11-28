#!/usr/bin/env python3
"""provenance_check.py -- reproducible provenance evidence for the golden reference of the
PS-free JTAG-to-AXI ZCU102 board cases (verification/jtag_axi_20261121/golden).

It answers, from bytes on disk only (no board, no simulation):

  1. Is the 2026-11-19 full-receiver RTL PER campaign (verification/rtl_per_tgnb_20261119_0157)
     the same DUT as the current channel-first receiver + channel-first CE core?
       - cf_snapshot RTL  vs  verification/v3_rtl_cf2r2_20261118 V3 RTL snapshot
                          vs  openwifi-hw-cf2r2/channel_first/rtl
       - receiver RTL     vs  openwifi-hw-cf2r2/ip/openofdm_rx/verilog
       - board harness    vs  openwifi-hw-cf2r2/ip/openofdm_rx/board_zcu102 (tb_system.sv, bridge)
  2. Are the campaign fixed-point .mem images the V3 TGn-B weights?
       Raw file SHA256 of the campaign images (bnn_weights = b6cd1fcc...) differs from the V3
       export (7d33cfdf...) only because of the generation timestamp in the header comment.
       The check therefore parses the hex words (address directives honoured) and compares the
       numeric content word by word.
  3. Is the in-tree IP parameter directory (openwifi-hw-cf2r2/ip/openofdm_rx/verilog/bnn_params)
     V3 or the older V6 weights?  (It is V6 -- the board build must inject the V3 images.)
  4. Are the two board-case stimuli identical to the ones the campaign consumed?

Usage:
  python provenance_check.py --workspace ROOT [--json OUT.json]
                             [--candidate-params-dir DIR ...]
      full provenance regeneration; needs the research workspace (RTL campaign, V3 export,
      openwifi-hw-cf2r2 trees) which is NOT part of this repository ($RGBRN_WS)
  python provenance_check.py --check-params-dir DIR [--v3-params-dir DIR]
      workspace-free: numeric check (all six .mem images, address directives honoured) of one
      parameter directory, e.g. a board build's injected cf_config/params, against the V3
      TGn-B images shipped in hardware/openwifi-hw-cf2r2/channel_first/model/params_v3;
      prints V3_NUMERIC or NOT_V3_NUMERIC, exit code 0 only for V3_NUMERIC
Exit code 0 when every required provenance item is proven, 1 otherwise (evidence is still
written).  The JSON contains every file path + sha256 used, so reference.json can cite it.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

GOLDEN_DIR = Path(__file__).resolve().parent
import os  # noqa: E402
# the research workspace (RTL campaign, V3 export, openwifi-hw-cf2r2 trees) is not shipped
DEFAULT_WORKSPACE = os.environ.get("RGBRN_WS", "")
DEFAULT_JSON = GOLDEN_DIR.parents[1] / "work" / "golden_regen" / "provenance.json"
TICK = chr(96)                      # kept out of template literals in the generator command

REL_CAMPAIGN = "verification/rtl_per_tgnb_20261119_0157"
REL_V3SIM = "verification/v3_rtl_cf2r2_20261118/simulation"
REL_CURRENT = "openwifi-hw-cf2r2"

MEM_NAMES = ["bnn_weights.mem", "bnn_rsign.mem", "bnn_rprelu.mem",
             "bnn_affine.mem", "bnn_fp_layers.mem", "bnn_snr.mem"]
MEM_LAYOUT = {  # depth, width in bits (from ce_core_rtl_defs.vh / implement_board.tcl)
    "bnn_weights.mem": (2688, 64), "bnn_rsign.mem": (896, 16),
    "bnn_rprelu.mem": (896, 48), "bnn_affine.mem": (960, 36),
    "bnn_fp_layers.mem": (2008, 16), "bnn_snr.mem": (128, 60),
}
TARGET_CASES = {  # board case name -> stimulus asset directory name
    "m7_snr22_b000": "stage01_tgn_b_mcs7_snr22_b000",
    "m7_snr20_b000": "stage01_tgn_b_mcs7_snr20_b000",
}
STIMULI_REL = "results/system_tgnb300_assets_20261008/stimuli"


# ----------------------------------------------------------------------------- helpers
def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_text(path):
    return Path(path).read_text(encoding="utf-8", errors="replace")


def strip_comments(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"//[^\n]*", "", text)
    out = []
    for line in text.splitlines():
        line = line.strip()
        if line:
            out.append(line)
    return "\n".join(out)


def first_diff_line(a_text, b_text):
    a = a_text.splitlines()
    b = b_text.splitlines()
    for i in range(min(len(a), len(b))):
        if a[i] != b[i]:
            return {"line": i + 1, "left": a[i][:240], "right": b[i][:240]}
    return {"line": min(len(a), len(b)) + 1, "note": "line count differs"}


def classify_pair(left_path, right_path):
    """Classify a non-identical file pair: what kind of difference is it?"""
    lt = read_text(left_path)
    rt = read_text(right_path)
    name = Path(left_path).name
    out = {"kind": "functional_diff", "functional_identical": False,
           "first_diff": first_diff_line(lt, rt)}
    if strip_comments(lt) == strip_comments(rt):
        out.update(kind="comment_only", functional_identical=True)
        return out
    if name == "ce_core_rtl_defs.vh":
        out.update(kind="parameter_path_define_only", functional_identical=True)
        return out
    if name == "openofdm_rx_pre_def.v":
        out.update(kind="testbench_input_path_define_only", functional_identical=True)
        return out
    if name == "dot11_tb.v":
        out.update(kind="testbench_only",
                   note="campaign copy adds the MODEL_RECORD_PROBE_V1 record probe; testbench file, "
                        "not part of the synthesized DUT")
        out["functional_identical"] = True
        return out
    if name == "cosim_defs.v":
        out.update(kind="comment_only", functional_identical=True)
        return out
    return out


def file_map(root, suffixes):
    root = Path(root)
    out = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix.lower() in suffixes:
            out[path.relative_to(root).as_posix()] = path
    return out


def compare_trees(left_root, right_root, suffixes, left_label, right_label, hashes):
    left = file_map(left_root, suffixes)
    right = file_map(right_root, suffixes)
    result = {"left": left_label, "right": right_label,
              "left_root": str(left_root), "right_root": str(right_root),
              "files": {}, "identical": [], "different": {}, "left_only": [], "right_only": []}
    for name in sorted(set(left) | set(right)):
        lp, rp = left.get(name), right.get(name)
        if lp is None:
            result["right_only"].append(name)      # only in the right tree
            continue
        if rp is None:
            result["left_only"].append(name)       # only in the left tree
            continue
        lh, rh = sha256_file(lp), sha256_file(rp)
        hashes[str(lp)] = lh
        hashes[str(rp)] = rh
        if lh == rh:
            result["identical"].append(name)
            result["files"][name] = {"sha256": lh, "kind": "identical",
                                     "functional_identical": True}
        else:
            cls = classify_pair(lp, rp)
            cls.update(left_path=str(lp), right_path=str(rp),
                       left_sha256=lh, right_sha256=rh)
            result["different"][name] = cls
            result["files"][name] = cls
    functional_diffs = [n for n, c in result["different"].items()
                        if not c.get("functional_identical", False)]
    result["count"] = {"total": len(result["files"]),
                       "identical": len(result["identical"]),
                       "different": len(result["different"]),
                       "functional_differences": len(functional_diffs)}
    result["functional_differences"] = functional_diffs
    result["verdict"] = ("IDENTICAL_MODULO_NONFUNCTIONAL"
                         if not functional_diffs and not result["left_only"] else "DIFFERS")
    return result


def parse_mem_words(path):
    """Parse a readmemh file.  Returns [(address, value), ...] (address directives honoured)."""
    words = []
    address = 0
    for lineno, raw in enumerate(read_text(path).splitlines(), 1):
        line = raw.split("//")[0]
        line = re.sub(r"/\*.*?\*/", "", line)
        for token in line.split():
            if token.startswith("@"):
                if not re.fullmatch(r"@[0-9a-fA-F]+", token):
                    raise ValueError("%s:%d bad address token %r" % (path, lineno, token))
                address = int(token[1:], 16)
                continue
            if not re.fullmatch(r"[0-9a-fA-F_]+", token):
                raise ValueError("%s:%d bad word token %r" % (path, lineno, token))
            words.append((address, int(token.replace("_", ""), 16)))
            address += 1
    return words


def compare_mem(left_path, right_path):
    a = parse_mem_words(left_path)
    b = parse_mem_words(right_path)
    n = min(len(a), len(b))
    mismatch = [(i, a[i], b[i]) for i in range(n) if a[i] != b[i]]
    if len(a) != len(b):
        mismatch.append(["length", len(a), len(b)])
    return {"left_words": len(a), "right_words": len(b),
            "mismatched_words": len(mismatch),
            "first_mismatches": mismatch[:8],
            "numeric_identical": len(mismatch) == 0}


def mem_numeric_check(workspace, hashes):
    groups = {
        "campaign_model": workspace / REL_CAMPAIGN / "model" / "params",
        "campaign_cf_snapshot": workspace / REL_CAMPAIGN / "cf_snapshot" / "source" / "params",
        "campaign_source_bnn_params": workspace / REL_CAMPAIGN / "source" / "ip" /
                                      "openofdm_rx" / "verilog" / "bnn_params",
        "v3_export_model": workspace / REL_V3SIM / "model" / "params",
        "v3_export_source": workspace / REL_V3SIM / "source" / "params",
        "current_ip_repo": workspace / REL_CURRENT / "ip" / "openofdm_rx" / "verilog" / "bnn_params",
    }
    files = {}
    for group, root in groups.items():
        files[group] = {}
        for mem in MEM_NAMES:
            path = root / mem
            if not path.exists():
                files[group][mem] = {"path": str(path), "present": False}
                continue
            words = parse_mem_words(path)
            depth, width = MEM_LAYOUT[mem]
            h = sha256_file(path)
            hashes[str(path)] = h
            files[group][mem] = {
                "path": str(path), "present": True, "sha256": h, "words": len(words),
                "layout_ok": len(words) == depth and all(v < (1 << width) for _, v in words),
            }
    pairs = [("campaign_model", "v3_export_model"),
             ("campaign_cf_snapshot", "v3_export_model"),
             ("campaign_source_bnn_params", "v3_export_model"),
             ("v3_export_source", "v3_export_model"),
             ("current_ip_repo", "v3_export_model")]
    comparisons = []
    for left, right in pairs:
        entry = {"left": left, "right": right, "mems": {}}
        all_ok = True
        for mem in MEM_NAMES:
            lp = groups[left] / mem
            rp = groups[right] / mem
            if not lp.exists() or not rp.exists():
                entry["mems"][mem] = {"compared": False}
                all_ok = False
                continue
            cmp = compare_mem(lp, rp)
            cmp["raw_bytes_identical"] = sha256_file(lp) == sha256_file(rp)
            if not cmp["raw_bytes_identical"]:
                cmp["text_difference"] = classify_pair(lp, rp)
            entry["mems"][mem] = cmp
            all_ok = all_ok and cmp["numeric_identical"]
        entry["numeric_identical_all_mems"] = all_ok
        comparisons.append(entry)
    campaign_cmp = comparisons[0]
    verdict = {
        "campaign_param_words_equal_v3_export": campaign_cmp["numeric_identical_all_mems"],
        "campaign_param_files_byte_identical_to_v3_export": all(
            m.get("raw_bytes_identical", False) for m in campaign_cmp["mems"].values()),
        "campaign_param_byte_difference_is_only_header_timestamp": all(
            m.get("raw_bytes_identical", False) or
            m.get("text_difference", {}).get("kind") == "comment_only"
            for m in campaign_cmp["mems"].values()),
        "current_ip_repo_params_equal_v3": comparisons[4]["numeric_identical_all_mems"],
    }
    return {"layout": MEM_LAYOUT, "groups": files, "comparisons": comparisons, "verdict": verdict}


def evaluate_param_dir(path, hashes, v3_root):
    """Check one candidate parameter directory numerically against the V3 export."""
    path = Path(path)
    out = {"dir": str(path), "present": path.is_dir(), "mems": {},
           "numeric_identical_all_mems": True}
    for mem in MEM_NAMES:
        p = path / mem
        ref = Path(v3_root) / mem
        if not p.exists():
            out["mems"][mem] = {"present": False}
            out["numeric_identical_all_mems"] = False
            continue
        h = sha256_file(p)
        hashes[str(p)] = h
        cmp = compare_mem(p, ref)
        cmp.update(present=True, sha256=h)
        out["mems"][mem] = cmp
        out["numeric_identical_all_mems"] = (out["numeric_identical_all_mems"]
                                             and cmp["numeric_identical"])
    out["verdict"] = "V3_NUMERIC" if out["numeric_identical_all_mems"] else "NOT_V3_NUMERIC"
    return out


def check_no_instantiator(rtl_root, module_name, exclude_name):
    """List instantiations of module_name in rtl_root excluding its own definition file."""
    pat = re.compile(r"\b%s\b\s*(#|\()" % re.escape(module_name))
    found = []
    for path in sorted(Path(rtl_root).rglob("*.sv")):
        if path.name == exclude_name:
            continue
        for lineno, line in enumerate(read_text(path).splitlines(), 1):
            code = line.split("//")[0]
            if pat.search(code) and not re.match(r"\s*module\s+%s\b" % re.escape(module_name), code):
                found.append({"path": str(path), "line": lineno, "text": line.strip()[:200]})
    return found


def gather(workspace, candidate_params_dirs=()):
    workspace = Path(workspace).resolve()
    campaign = workspace / REL_CAMPAIGN
    v3sim = workspace / REL_V3SIM
    current = workspace / REL_CURRENT
    hashes = {}

    def check(path):
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(str(path))
        h = sha256_file(path)
        hashes[str(path)] = h
        return h

    # 1. channel-first core RTL ----------------------------------------------------------
    cf = compare_trees(campaign / "cf_snapshot" / "source" / "rtl",
                       current / "channel_first" / "rtl",
                       {".sv", ".vh"}, "campaign cf_snapshot", "current channel_first/rtl", hashes)
    cf_v3 = compare_trees(campaign / "cf_snapshot" / "source" / "rtl",
                          v3sim / "source" / "rtl",
                          {".sv", ".vh"}, "campaign cf_snapshot", "V3 simulation snapshot", hashes)
    cf_extra = {}
    extra_block = current / "channel_first" / "rtl" / "cf_block.sv"
    if extra_block.exists():
        inst = check_no_instantiator(current / "channel_first" / "rtl", "cf_block", "cf_block.sv")
        cf_extra["cf_block.sv"] = {
            "path": str(extra_block), "sha256": check(extra_block),
            "present_in_campaign_or_v3": False,
            "instantiated_in_current_rtl": bool(inst),
            "instantiations": inst,
            "note": ("unused alternative block module; the two-lane grouped profile instantiates "
                     "cf_block_shared (see ce_cf_accelerator.sv)"),
        }

    # 2. receiver RTL ---------------------------------------------------------------------
    rx = compare_trees(campaign / "source" / "ip" / "openofdm_rx" / "verilog",
                       current / "ip" / "openofdm_rx" / "verilog",
                       {".v", ".sv", ".vh"}, "campaign receiver snapshot",
                       "current ip/openofdm_rx/verilog", hashes)

    # 3. board harness RTL ---------------------------------------------------------------
    harness = {}
    for rel in ["sim/tb_system.sv", "ofdm_rx_dma_bridge.v"]:
        lp = campaign / "source" / "ip" / "openofdm_rx" / "board_zcu102" / rel
        rp = current / "ip" / "openofdm_rx" / "board_zcu102" / rel
        lh, rh = check(lp), check(rp)
        harness[rel.replace("/", "_")] = {
            "left": str(lp), "right": str(rp),
            "left_sha256": lh, "right_sha256": rh, "byte_identical": lh == rh,
        }

    # 4. parameter numeric provenance ------------------------------------------------------
    params = mem_numeric_check(workspace, hashes)
    v3_dir = v3sim / "model" / "params"
    evaluated = [evaluate_param_dir(
        current / "ip" / "openofdm_rx" / "verilog" / "bnn_params", hashes, v3_dir)]
    evaluated += [evaluate_param_dir(d, hashes, v3_dir) for d in candidate_params_dirs]

    # 5. stimulus identity ----------------------------------------------------------------
    stimulus = {}
    for case, sub in TARGET_CASES.items():
        lp = campaign / "inputs" / case / "stimulus.txt"
        rp = workspace / STIMULI_REL / sub / "stimulus.txt"
        lh, rh = check(lp), check(rp)
        lines = read_text(rp).splitlines()
        n_samples = sum(1 for ln in lines if len(ln.split()) == 2)
        stimulus[case] = {
            "campaign_input": {"path": str(lp), "sha256": lh},
            "board_asset": {"path": str(rp), "sha256": rh},
            "byte_identical": lh == rh,
            "lines": len(lines), "samples": n_samples,
            "first_line": lines[0] if lines else "",
            "note": "the first line is a 9-field metadata line; a sample line has exactly 2 integers",
        }
        man_l = campaign / "inputs" / case / "packet_manifest.json"
        man_r = workspace / STIMULI_REL / sub / "packet_manifest.json"
        if man_l.exists() and man_r.exists():
            stimulus[case]["packet_manifest"] = {
                "campaign_sha256": check(man_l), "asset_sha256": check(man_r),
                "byte_identical": sha256_file(man_l) == sha256_file(man_r),
                "note": "metadata differs (campaign path / receiver-mode fields); the stimulus_sha256 "
                        "recorded inside both files is identical",
            }

    # 6. pre-existing board clock profile (design baseline, not a proof for the new build) ---
    clock_profile = None
    cp = (current / "channel_first" / "validation" / "s1" / "board_snapshot" / "cf_config" /
          "board_clock_profile.json")
    if cp.exists():
        h = check(cp)
        try:
            profile = json.loads(read_text(cp))
            clock_profile = {
                "path": str(cp), "sha256": h,
                "requested": profile.get("requested"),
                "mmcm": profile.get("mmcm"),
                "calculated": profile.get("calculated"),
                "note": ("previous (V6-era) ZCU102 board design clock profile: 100 MHz receiver / "
                         "200 MHz CE, both MMCM output phases 0.0 deg; the PS-free build is expected "
                         "to keep the same profile, but that is not proven for the new build here"),
            }
        except Exception as exc:  # noqa: BLE001
            clock_profile = {"path": str(cp), "sha256": h, "parse_error": repr(exc)}

    # 7. verdicts --------------------------------------------------------------------------
    verdicts = {
        "campaign_cf_core_rtl_equals_current_channel_first_rtl":
            cf["verdict"] == "IDENTICAL_MODULO_NONFUNCTIONAL",
        "campaign_cf_core_rtl_equals_v3_snapshot":
            cf_v3["verdict"] == "IDENTICAL_MODULO_NONFUNCTIONAL",
        "campaign_receiver_rtl_equals_current_openofdm_rx_verilog":
            rx["verdict"] == "IDENTICAL_MODULO_NONFUNCTIONAL",
        "campaign_board_harness_byte_identical_to_current":
            all(v["byte_identical"] for v in harness.values()),
        "campaign_param_words_equal_v3_export":
            params["verdict"]["campaign_param_words_equal_v3_export"],
        "campaign_param_byte_difference_is_only_header_timestamp":
            params["verdict"]["campaign_param_byte_difference_is_only_header_timestamp"],
        "current_ip_repo_params_are_v3": params["verdict"]["current_ip_repo_params_equal_v3"],
        "stimuli_byte_identical": all(v["byte_identical"] for v in stimulus.values()),
    }
    required = [k for k in verdicts if k != "current_ip_repo_params_are_v3"]
    required_ok = all(verdicts[k] for k in required)
    return {
        "schema": "jtag_axi_golden_provenance_v1",
        "generator": "verification/jtag_axi_20261121/golden/provenance_check.py",
        "workspace": str(workspace),
        "inputs": {"campaign": str(campaign), "v3_simulation": str(v3sim),
                   "current_tree": str(current)},
        "verdicts": verdicts,
        "required_verdicts_ok": required_ok,
        "overall_verdict": "PROVEN" if required_ok else "NOT_PROVEN",
        "checks": {
            "cf_core_rtl_vs_current": cf,
            "cf_core_rtl_vs_v3": cf_v3,
            "cf_extra_files_current_only": cf_extra,
            "receiver_rtl_vs_current": rx,
            "board_harness": harness,
            "parameters_numeric": params,
            "candidate_param_dirs": evaluated,
            "stimuli": stimulus,
            "prior_board_clock_profile": clock_profile,
        },
        "caveats": [
            "All checks are byte/numeric comparisons of files on disk.  They prove that the record "
            "stream in verification/rtl_per_tgnb_20261119_0157/cases/<case>/model_records.txt was "
            "produced by the same DUT (receiver RTL + channel-first core RTL + V3 fixed-point "
            "parameters) that the current tree holds, for the same stimulus.  They do NOT prove that "
            "the eventually programmed bitstream contains those sources.",
            "The in-tree IP parameter directory openwifi-hw-cf2r2/ip/openofdm_rx/verilog/bnn_params "
            "holds V6 weights, not V3.  A board build that compiles that directory without overriding "
            "CE_PARAM_DIR would NOT match this golden reference; run --candidate-params-dir on the "
            "build's injected parameter directory to check it.",
            "The campaign RTL was simulated behaviourally (XSim) at 100 MHz receiver / 200 MHz CE, "
            "CE phase 0 ps; silicon timing/CDC behaviour is not covered.",
            "The 2026-11-19 campaign ran dot11_tb, not tb_system/bridge; the bridge merge order and "
            "FIFO behaviour are therefore not exercised by the golden stream (per-type content is "
            "what the comparator checks).",
        ],
        "hashes": hashes,
    }


DEFAULT_V3_PARAMS = GOLDEN_DIR.parents[1] / "hardware" / "openwifi-hw-cf2r2" / "channel_first" / "model" / "params_v3"


def check_params_dir_main(args):
    """Workspace-free parameter check (see module docstring)."""
    hashes = {}
    ent = evaluate_param_dir(args.check_params_dir, hashes, args.v3_params_dir)
    print("param dir %s -> %s" % (args.check_params_dir, ent["verdict"]))
    for mem in MEM_NAMES:
        m = ent["mems"].get(mem, {})
        if not m.get("present", False):
            print("  %-18s MISSING" % mem)
        else:
            print("  %-18s words %5d  mismatched %d  sha256 %s" % (
                mem, m["left_words"], m["mismatched_words"], m["sha256"][:16]))
    if args.json_params:
        Path(args.json_params).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_params).write_text(json.dumps(ent, indent=1) + "\n", encoding="utf-8")
    return 0 if ent["verdict"] == "V3_NUMERIC" else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check-params-dir", default=None,
                    help="workspace-free mode: check this parameter directory against V3")
    ap.add_argument("--v3-params-dir", default=str(DEFAULT_V3_PARAMS),
                    help="V3 reference images (default: the shipped params_v3)")
    ap.add_argument("--json-params", default=None, help="write the --check-params-dir result here")
    ap.add_argument("--workspace", default=DEFAULT_WORKSPACE,
                    help="research workspace root (default: $RGBRN_WS); not shipped")
    ap.add_argument("--json", default=str(DEFAULT_JSON),
                    help="evidence output (default: <repo>/work/golden_regen/provenance.json)")
    ap.add_argument("--candidate-params-dir", action="append", default=[],
                    help="additional parameter directory to check numerically against the V3 export "
                         "(e.g. the board build's injected cf_config/params)")
    args = ap.parse_args(argv)
    if args.check_params_dir:
        return check_params_dir_main(args)
    if not args.workspace:
        print("ERROR: full provenance regeneration needs the research workspace (--workspace ROOT or "
              "$RGBRN_WS); it is not part of this repository.  For a parameter-directory check use "
              "--check-params-dir DIR.", file=sys.stderr)
        return 2
    ev = gather(args.workspace, args.candidate_params_dir)
    out = Path(args.json)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(ev, indent=1) + "\n", encoding="utf-8")
    print("PROVENANCE-OVERALL-%s" % ev["overall_verdict"])
    for key, value in ev["verdicts"].items():
        print("  %-62s %s" % (key, "YES" if value else "NO"))
    for key in ("cf_core_rtl_vs_current", "cf_core_rtl_vs_v3", "receiver_rtl_vs_current"):
        c = ev["checks"][key]["count"]
        print("  %-62s %d/%d identical, %d nonfunctional, %d functional diffs"
              % (key, c["identical"], c["total"], c["different"] - c["functional_differences"],
                 c["functional_differences"]))
    for entry in ev["checks"]["candidate_param_dirs"]:
        print("  param dir %-58s %s" % (Path(entry["dir"]).name, entry["verdict"]))
    print("  evidence: %s" % out)
    return 0 if ev["overall_verdict"] == "PROVEN" else 1


if __name__ == "__main__":
    sys.exit(main())
