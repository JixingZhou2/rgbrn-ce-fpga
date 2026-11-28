"""Prepare only the authorized 7/9/11/13 dB MCS3 extension; never run a receiver.

Reuses the exact existing 200 MCS3 transmitter waveforms, CIRs and PSDUs.
The official full-packet filter evidence is reverified and retained, not rerun.
New independent noise uses seed 20261012 and a separate namespace. Existing
assets and all receiver results are read-only. Any existing output is refused.
"""
from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import shutil
import sys

import _paths  # noqa: F401  (sets sys.path; repository-relative)
from _paths import ROOT
from _binding import declared_input_files, load, sha
from prepare_tgnb_mcs3_system_assets import verify_mcs3_tx_record
from tgnb_mcs3_dense_stimuli import build_case, load_channel_bank, write_json

SNRS = (7, 9, 11, 13)
SEED = 20261012
NOISE_NAMESPACE = "tgnb-mcs3-dense-system-v1"
# Base library: the MCS3 assets of prepare_tgnb_mcs3_system_assets.py (default output folder below).
DEFAULT_BASE = ROOT / "work/system_tgnb_mcs3_200_assets"
# Digests of manifest.json / cases.json of the base library that the paper used. A regenerated library embeds
# the absolute path of the machine that generated it, so its manifest has another digest; the exact-digest
# check is therefore opt-in (--base-assets-sha256 / --base-cases-sha256) and these values are the documented
# reference. The structural checks (200 packets, 220 cases, 2200 inputs, seeds, noise namespace) always run.
BASE_ASSET_SHA256 = "5a9429be14caff0e094a6563c243e8aa3ea2d40296bc1c5c55bb517b9da62106"
BASE_CASES_SHA256 = "7317669f883a0891dceef1c266613b41d54e0624394dc3a520c4610327ae0fcf"
PAIRED_FIELDS = ("packet_id", "packet_index", "stage", "profile", "channel_id", "channel_seed",
                 "channel_bank_manifest_sha256", "channel_bank_data_sha256", "channel_fingerprint",
                 "cir_double_sha256", "cir_real", "cir_imag", "iq_source_sha256", "payload_hex",
                 "psdu_hex", "psdu_sha256", "mcs", "bits_per_subcarrier", "received_signal_power",
                 "power_interval_start", "power_interval_stop")


def source_hashes():
    names = ("1_dataset_generation/system_iq/prepare_tgnb_mcs3_dense_assets.py",
             "1_dataset_generation/system_iq/tgnb_mcs3_dense_stimuli.py",
             "1_dataset_generation/system_iq/prepare_tgnb_mcs3_system_assets.py",
             "1_dataset_generation/system_iq/tgnb_mcs3_system_stimuli.py",
             "1_dataset_generation/system_iq/_binding.py", "2_training/paper_experiments/system_stimuli.py",
             "2_training/paper_experiments/data.py")
    return {name: sha(ROOT / name) for name in names}


def case_plan(*, seed=SEED, snrs=SNRS):
    if type(seed) is not int or seed != SEED or tuple(snrs) != SNRS:
        raise ValueError("Only seed 20261012 and the authorized 7/9/11/13 dB grid are allowed")
    return [dict(stage=stage, snr_db=float(snr), packet_indices=list(range(first, first + 10)),
                 case_id=f"stage{stage:02d}_tgn_b_mcs3_dense_snr{snr:g}_b{first // 10:03d}")
            for stage in (1, 2) for snr in SNRS
            for first in range((stage - 1) * 100, stage * 100, 10)]


def verify_base(folder, expected_asset_sha256=None, expected_cases_sha256=None):
    folder = Path(folder).resolve()
    path = folder / "manifest.json"
    if expected_asset_sha256 and sha(path) != expected_asset_sha256:
        raise ValueError("Exact frozen baseline MCS3 asset manifest required")
    manifest = load(path)
    if (manifest.get("status") != "completed" or manifest.get("test_fixture") is not False
            or manifest.get("mcs") != 3 or manifest.get("seed") != 20261011
            or manifest.get("packet_count") != 200 or manifest.get("case_count") != 220
            or manifest.get("packet_snr_inputs") != 2200
            or (expected_cases_sha256 and manifest.get("cases_sha256") != expected_cases_sha256)):
        raise ValueError("Base MCS3 scientific protocol differs")
    evidence = declared_input_files(path)
    waveform_manifest = Path(manifest["waveform_manifest"])
    if sha(waveform_manifest) != manifest["waveform_manifest_sha256"]:
        raise ValueError("Base waveform manifest binding differs")
    evidence.update(declared_input_files(waveform_manifest))
    bank = load_channel_bank(manifest["channel_bank"])
    if (bank["manifest_sha256"] != manifest["channel_bank_sha256"]
            or bank["data_sha256"] != manifest["channel_bank_data_sha256"]):
        raise ValueError("Base official channel bank binding differs")
    evidence.update(declared_input_files(manifest["channel_bank"]))
    records = load(folder / "waveform_records.json")
    if len(records) != 200 or [r["packet_index"] for r in records] != list(range(200)):
        raise ValueError("Exactly the same 200 MCS3 packet identities are required")
    tx_records = load(waveform_manifest)["packets"]
    by_id = {r["packet_id"]: r for r in tx_records}
    for record in records:
        verify_mcs3_tx_record(record)
        if sha(record["iq_file"]) != record["iq_sha256"]:
            raise ValueError("Frozen clean waveform changed")
        tx = by_id.get(record["packet_id"], {})
        if any(record[k] != tx.get(k) for k in ("payload_hex", "psdu_hex", "psdu_sha256", "mcs", "configuration")):
            raise ValueError("Waveform identity differs from actual MATLAB transmitter record")
    old_audit = load(folder / manifest["independence_audit"])
    if old_audit.get("passed") is not True:
        raise ValueError("Original data exclusion and channel/payload pairing audit failed")
    for raw, digest in old_audit["evidence_sha256"].items():
        if sha(raw) != digest: raise ValueError("Original exclusion evidence changed")
        evidence[str(Path(raw).resolve())] = digest
    official_dir = folder / Path(manifest["official_full_packet_filter_audit"]).parent
    official = load(official_dir / "audit.json")
    if official.get("passed") is not True or official.get("bank_manifest_sha256") != bank["manifest_sha256"]:
        raise ValueError("Original actual-packet official filter evidence failed")
    for name, digest in official["artifacts_sha256"].items():
        if sha(official_dir / name) != digest: raise ValueError("Official packet filter evidence changed")
    for row in official["rows"]:
        if row["waveform_sha256"] != records[row["packet_index"]]["iq_sha256"]:
            raise ValueError("Official filter comparison used a different MCS3 waveform")
    cases = load(folder / "cases.json")
    old_packets, old_noise, counts = {}, set(), Counter()
    for case in cases:
        if sha(case["manifest"]) != case["manifest_sha256"] or sha(case["stimulus"]) != case["stimulus_sha256"]:
            raise ValueError("Frozen base case changed")
        packet_manifest = load(case["manifest"])
        if packet_manifest.get("seed") != 20261011 or packet_manifest.get("noise_namespace") != "tgnb-mcs3-system-v1":
            raise ValueError("Base noise protocol differs")
        for packet in packet_manifest["packets"]:
            index = packet["packet_index"]
            if index in old_packets and any(packet[k] != old_packets[index][k] for k in PAIRED_FIELDS):
                raise ValueError("Base packet/channel identity changes across SNR")
            old_packets[index] = packet
            old_noise.add(packet["noise_realization_sha256"])
            counts[(case["snr_db"], index)] += 1
    if len(cases) != 220 or len(counts) != 2200 or set(counts.values()) != {1} or len(old_noise) != 2200:
        raise ValueError("Baseline does not contain exactly 2200 unique packet/SNR/noise inputs")
    return manifest, records, bank, evidence, official_dir, old_packets, old_noise


def audit_generated(cases, old_packets, old_noise):
    counts, noise, rows = Counter(), set(), []
    for case in cases:
        manifest = load(case["manifest"])
        if (manifest.get("seed") != SEED or manifest.get("noise_namespace") != NOISE_NAMESPACE
                or manifest.get("receiver_selection_applied") is not False
                or manifest.get("detection_selection_applied") is not False):
            raise ValueError("New stimulus noise/selection protocol differs")
        if len(manifest["packets"]) != 10 or case["packet_count"] != 10:
            raise ValueError("Exactly ten packets per case required")
        if sha(case["manifest"]) != case["manifest_sha256"] or sha(case["stimulus"]) != case["stimulus_sha256"]:
            raise ValueError("New case binding differs")
        for packet in manifest["packets"]:
            index = packet["packet_index"]
            if index not in old_packets or any(packet[k] != old_packets[index][k] for k in PAIRED_FIELDS):
                raise ValueError("Dense input changed an existing channel, payload, waveform or power reference")
            digest = packet["noise_realization_sha256"]
            if digest in old_noise or digest in noise:
                raise ValueError("New noise overlaps the old grid or another new packet/SNR")
            noise.add(digest)
            counts[(case["snr_db"], index)] += 1
            rows.append(dict(stage=case["stage"], snr_db=case["snr_db"], packet_index=index,
                psdu_sha256=packet["psdu_sha256"], cir_double_sha256=packet["cir_double_sha256"],
                waveform_sha256=packet["iq_source_sha256"], noise_realization_sha256=digest))
    expected = {(float(snr), index) for snr in SNRS for index in range(200)}
    if len(cases) != 80 or set(counts) != expected or set(counts.values()) != {1} or len(noise) != 800:
        raise ValueError("Dense extension must contain exactly 80 cases and 800 distinct packet/SNR inputs")
    if Counter(c["stage"] for c in cases) != Counter({1: 40, 2: 40}):
        raise ValueError("Two disjoint 100-packet cohorts are required")
    return dict(passed=True,packet_snr_inputs=800,old_packet_snr_inputs=2200,noise_overlap_count=0,
        unique_new_noise_realizations=800,noise_seed=SEED,noise_namespace=NOISE_NAMESPACE,
        same_psdu_cir_waveform=True,no_receiver_selection=True,reused_receiver_trials=0,
        per_snr_packet_count=200,stage_packet_index_ranges=[[0,99],[100,199]],rows=rows)


def prepare_assets(out_dir, *, base_assets=DEFAULT_BASE, seed=SEED,
                   base_assets_sha256=None, base_cases_sha256=None):
    out = Path(out_dir).resolve()
    if out.exists(): raise FileExistsError(out)
    plan_cases = case_plan(seed=seed)
    base, records, bank, evidence, official_dir, old_packets, old_noise = verify_base(
        base_assets, base_assets_sha256, base_cases_sha256)
    sources = source_hashes()
    out.mkdir(parents=True)
    plan = dict(schema_version=1,packet_count=200,stage_size=100,stages=2,batch_size=10,
        snrs=list(SNRS),seed=seed,mcs=3,psdu_bytes=128,payload_bytes=124,fcs_bytes=4,
        guard_interval="Long",channel_bandwidth="CBW20",aggregation=False,channel_model="TGn-B",
        source_sha256=sources,no_receiver_selection=True,paired_prior_mcs7=True,
        base_mcs3_assets=str(Path(base_assets).resolve()),
        base_mcs3_assets_sha256=sha(Path(base_assets) / "manifest.json"),
        base_mcs3_cases_sha256=base["cases_sha256"],
        paper_reference_base_assets_sha256=BASE_ASSET_SHA256,
        paper_reference_base_cases_sha256=BASE_CASES_SHA256,noise_namespace=NOISE_NAMESPACE,
        scope="Additional 7/9/11/13 dB MCS3 points with identical 200 transmitter waveforms/CIRs/PSDUs and fresh independent noise; no previous receiver trials reused")
    write_json(out / "plan.json", plan)
    write_json(out / "waveform_records.json", records)
    write_json(out / "parent_preservation_manifest.json", dict(passed=True,files=evidence,
        note="Read-only original assets, source and exclusion evidence reverified before and after new generation"))
    # Preserve exact prior evidence bytes. The separate applicability audit makes
    # explicit that this is evidence reuse, not another MATLAB execution.
    shutil.copytree(official_dir, out / "official_packet_filter")
    write_json(out / "official_filter_evidence_reuse.json", dict(passed=True,
        executed_this_extension=False,source_audit=str(official_dir / "audit.json"),
        source_audit_sha256=sha(official_dir / "audit.json"),source_assets_manifest_sha256=sha(Path(base_assets) / "manifest.json"),
        unchanged_waveform_manifest_sha256=base["waveform_manifest_sha256"],
        unchanged_channel_bank_manifest_sha256=bank["manifest_sha256"],
        rationale="The clean MCS3 transmitter samples, CIRs, full 17-tap filter, convolution/ADC processing and power interval are identical; only requested SNR and independent noise identity change. Original official full-packet validation is reused and not rerun."))
    cases=[]
    for item in plan_cases:
        directory = out / "stimuli" / item["case_id"]
        indices = item["packet_indices"]
        result = build_case(directory,waveform_records=[records[i] for i in indices],
            snr_db=item["snr_db"],channel_seed=seed,packet_indices=indices,channel_bank=bank)
        cases.append(dict(item,mcs=3,scenario="tgn_b",stimulus=result["stimulus_file"],
            stimulus_sha256=result["stimulus_sha256"],manifest=str(directory / "packet_manifest.json"),
            manifest_sha256=sha(directory / "packet_manifest.json"),packet_count=10,
            stride_samples=result["stride_samples"],clipped_components=result["clipped_components"]))
    write_json(out / "cases.json", cases)
    audit = audit_generated(cases, old_packets, old_noise)
    write_json(out / "noise_independence_audit.json", audit)
    write_json(out / "pairing_independence_audit.json", dict(passed=True,independent_from_training=True,
        paired_prior_mcs7=True,paired_prior_mcs3=True,selected_by_receiver=False,
        reused_prior_receiver_trials=0,noise_paired_across_estimators=True,noise_paired_with_base=False,
        system_payloads=200,unique_channels=200,system_packet_index_ranges=[[0,99],[100,199]],
        evidence_sha256=evidence,noise_independence_audit_sha256=sha(out / "noise_independence_audit.json"),
        scope="Inherited exact base MCS3 training/test exclusion and CIR/PSDU identities, all bindings reverified; new seed and namespace produce 800 disjoint noise identities."))
    for path, digest in evidence.items():
        if sha(path) != digest: raise ValueError("Protected base input changed during generation: " + path)
    if source_hashes() != sources: raise ValueError("Generator source changed during generation")
    artifacts = {p.relative_to(out).as_posix():sha(p) for p in sorted(out.rglob("*")) if p.is_file()}
    result = dict(plan,status="completed",test_fixture=False,scenario="tgn_b",profile="tgn_b_nlos",
        waveform_manifest=base["waveform_manifest"],waveform_manifest_sha256=base["waveform_manifest_sha256"],
        channel_bank=bank["path"],channel_bank_sha256=bank["manifest_sha256"],channel_bank_data_sha256=bank["data_sha256"],
        cases_file="cases.json",cases_sha256=sha(out / "cases.json"),waveform_count=200,
        case_count=80,packet_snr_inputs=800,independence_audit="pairing_independence_audit.json",
        independence_passed=True,paired_prior_mcs7_cir_psdu=True,
        official_full_packet_filter_audit="official_packet_filter/audit.json",official_filter_passed=True,
        official_filter_reexecuted=False,official_filter_evidence_reuse="official_filter_evidence_reuse.json",
        noise_independence_audit="noise_independence_audit.json",old_inputs_preserved=True,
        clipped_components=sum(c["clipped_components"] for c in cases),
        clipped_case_count=sum(c["clipped_components"] > 0 for c in cases),
        artifacts_sha256=artifacts,evidence_sha256=evidence)
    write_json(out / "manifest.json", result)
    print({k: result[k] for k in ("status","case_count","packet_snr_inputs","clipped_components")},flush=True)
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",required=True)
    p.add_argument("--base-assets",default=str(DEFAULT_BASE))
    p.add_argument("--seed",type=int,default=SEED)
    p.add_argument("--base-assets-sha256",default=None,
                   help="optional: required SHA-256 of the base manifest.json (paper reference value: %s)"%BASE_ASSET_SHA256)
    p.add_argument("--base-cases-sha256",default=None,
                   help="optional: required SHA-256 of the base cases.json (paper reference value: %s)"%BASE_CASES_SHA256)
    a=p.parse_args()
    prepare_assets(a.out,base_assets=a.base_assets,seed=a.seed,base_assets_sha256=a.base_assets_sha256,
                   base_cases_sha256=a.base_cases_sha256)


if __name__ == "__main__": main()
