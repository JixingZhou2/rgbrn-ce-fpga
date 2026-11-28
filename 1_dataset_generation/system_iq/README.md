# 1_dataset_generation/system_iq — system-level IQ stimuli for the PER experiments

The packet-error-rate (PER) experiments feed **whole 802.11n packets** (HT, CBW20, SISO, long guard interval, 124-byte payload +
4-byte FCS) through a TGn-B channel and AWGN into the receiver: the C++ campaigns of `3_simulation/`, the RTL runs, and the
board PER cohort of `5_board/`. This directory generates the INT16 stimulus libraries, i.e. the *input* of those runs. It
never starts a receiver and never uses a receiver decision to select packets (every transmitted slot stays in the PER
denominator, including missed detections and ADC-clipped slots).

## Contents

| File | Purpose |
|---|---|
| `prepare_tgnb_system_assets.py` | MCS 7 library: 300 fresh PSDUs, 300 fresh TGn-B realisations (MATLAB seeds 340000001 ... 340000300), 3 stages x 11 SNR x 10 batches = **330 cases**. Includes the independence audit and an official-MATLAB full-packet filter check. |
| `prepare_tgnb_mcs3_system_assets.py` | MCS 3 library **paired** with the first 200 CIRs and PSDUs of the MCS 7 library, fresh MCS 3 waveforms, independent noise: **220 cases**. |
| `prepare_tgnb_mcs3_dense_assets.py` | Dense MCS 3 extension at 7, 9, 11, 13 dB with the identical waveforms / CIRs / PSDUs and new independent noise: **80 cases**. |
| `tgnb_system_stimuli.py`, `tgnb_mcs3_system_stimuli.py`, `tgnb_mcs3_dense_stimuli.py` | `build_case`: channel filtering, AWGN, INT16 rounding / saturation and `stimulus.txt` + `packet_manifest.json` writing. The three differ only in MCS check and noise namespace. |
| `_paths.py`, `_binding.py` | Repository-relative `sys.path` set-up and the manifest-binding helper. |

The transmit-waveform generator (`generate_waveforms`, MATLAB `system_waveforms.m`) and the bank packager (`package_bank`, MATLAB
`tgnb_channel_bank.m`) are the ones in [`../data_generation/`](../data_generation) and [`../matlab/`](../matlab); the research workspace
used byte-identical copies under other names.

## Definition, counts and seeds

| Library | Packets | SNR points (dB) | Cases x packets | Noise seed and namespace | Slot stride |
|---|---|---|---|---|---|
| MCS 7 (`prepare_tgnb_system_assets.py`) | 300, 3 stages x 100 | 0, 5, 10, 15, 18, 20, 22, 25, 30, 35, 40 | 330 x 10 = 3,300 inputs | 20261010, `tgnb300-system-v1` | 1,620 samples |
| MCS 3 (`prepare_tgnb_mcs3_system_assets.py`) | 200 (first 200 of MCS 7), 2 stages | same 11 | 220 x 10 = 2,200 | 20261011, `tgnb-mcs3-system-v1` | 2,100 samples |
| MCS 3 dense (`prepare_tgnb_mcs3_dense_assets.py`) | the same 200 | 7, 9, 11, 13 | 80 x 10 = 800 | 20261012, `tgnb-mcs3-dense-system-v1` | 2,100 samples |

The SNR is the received active-packet time-domain signal power before ADC quantisation divided by the injected complex AWGN variance;
noise is independent across SNR points and shared by the compared estimators. Payloads are drawn from `SHA256(seed, packet_id)`; the 300
channel realisations use `wlanTGnChannel` Model-B (the same parameters as the training bank, a disjoint seed interval). The PER
campaigns of the paper used 200 packets per operating point (packets 0 ... 199); the board cohort takes 8 operating points x 20 batches
x 10 packets = 1,600 packets from these libraries: MCS 3 at 9, 10, 11, 13 dB and MCS 7 at 18, 20, 22, 25 dB.

## Commands (run from the repository root)

Prerequisites: steps 1 and 2 of [`../README.md`](../README.md) (`work/training_waveforms`, `work/channel_bank`), because the
independence audit compares the new libraries with them; MATLAB for the waveform and bank generation (`$MATLAB`, see `tools/repo_root.py`).
There is no smoke scale: the libraries are always generated in full (`.\run.ps1 data -Profile system-iq` runs the three commands below and
refuses `-Scale smoke`).

```powershell
# MCS 7 library: 300 packets, 330 cases
python -B 1_dataset_generation/system_iq/prepare_tgnb_system_assets.py --out work/system_tgnb300_assets
# MCS 3 library paired with it: 200 packets, 220 cases
python -B 1_dataset_generation/system_iq/prepare_tgnb_mcs3_system_assets.py --out work/system_tgnb_mcs3_200_assets
# dense MCS 3: 7/9/11/13 dB, 80 cases
python -B 1_dataset_generation/system_iq/prepare_tgnb_mcs3_dense_assets.py --out work/system_tgnb_mcs3_dense_assets
```

Defaults: `--paired-assets work/system_tgnb300_assets` (MCS 3), `--base-assets work/system_tgnb_mcs3_200_assets` (dense),
`--training-bank work/channel_bank/manifest.json` and `--waveform-exclusion work/training_waveforms/manifest.json` (MCS 7); extra
`--prior-campaign DIR` / `--waveform-exclusion MANIFEST` arguments add further exclusion evidence. All seeds are fixed by the scripts
(other values are refused). Output folders must not exist.

Each library holds `manifest.json` (hashes of all artefacts), `cases.json` (one entry per case with the SHA-256 of its stimulus),
`waveform_records.json`, `plan.json`, the audit files and `stimuli/<case_id>/{stimulus.txt,packet_manifest.json}`.
`stimulus.txt` is an openwifi-style INT16 I/Q file (header + `I Q` rows) that the C++ and RTL runners read directly. The three
libraries of the paper run hold 51.4 MB (MCS 7), 45.1 MB (MCS 3) and 16.8 MB (dense) of `stimulus.txt`.

The board cohort is selected with `5_board/per_campaign/make_cases.py --cohort-dir <dir>`, where `<dir>` holds the `stimuli/`
folders of the three libraries as `<dir>/{mcs7,mcs3_200,mcs3_dense}/stimuli` (copied or linked). The full C++ campaign scripts
of `3_simulation/system_per_cpp/` do not accept these libraries' manifests as they are (its README, "Inputs").

Measured in the paper run (`waveforms/manifest.json`, MATLAB log): 300 MCS 7 waveforms 8.1 s, system bank (300 CIRs) 1.4 s MATLAB loop,
200 MCS 3 waveforms 48.0 s; the Python case building was not timed separately (minutes in total). No clipping occurred in any of the
three libraries (`clipped_components` 0).

## Independence audit (what it covers in this repository)

The MCS 7 library is checked to be disjoint from the TGn-B training bank (seeds and CIR fingerprints of all 224,208 training realisations)
and from the training waveform library (payloads and packet ids). In the paper run the audit additionally compared against two earlier
exploratory system campaigns (121 and 201 channels) and three earlier waveform libraries that are **not** part of this repository; pass
them with `--prior-campaign` / `--waveform-exclusion` if you have them. The MCS 3 and dense scripts verify the pairing with the MCS 7
library and the noise disjointness (800 new noise realisations against the 2,200 of the base library).

The manifests of a library contain the absolute paths of the machine that generated it, so the manifest digests of a regenerated
library never equal the digests of the paper run. The scripts therefore check the structure and the content hashes always, and the
exact manifest digest of the paper's base library only when asked (`--paired-assets-sha256` for MCS 3 and `--base-assets-sha256` /
`--base-cases-sha256` for dense; the paper run's values are printed by `--help`). The `stimulus_sha256` values of the paper run are
the yardstick for the stimuli themselves.

## What was verified here

- All scripts byte-compile and answer `--help`.
- `build_case` of the three builders was run on the finished libraries of the paper run (waveform records and bank read from there):
  for three cases per library (first, middle, last: MCS 7 at 0, 20, 40 dB; MCS 3 at 0, 0, 40 dB; dense at 7, 7, 13 dB) the regenerated
  `stimulus.txt` has the SHA-256 recorded in the paper run's `cases.json` (9 of 9 identical).
- Not executed in this pass: the three `prepare_*` entry points end to end (the first two start MATLAB, which was not started here).
