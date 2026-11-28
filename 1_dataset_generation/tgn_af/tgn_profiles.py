"""TGn A-F profile table for the multi-profile generalization campaign.

The authoritative numbers are read from _probe_tgn_models.json (written by
probe_tgn_models.m with the exact MATLAB R2026a WLAN Toolbox
info(wlanTGnChannel(...)) values; the file recorded for the paper is shipped
next to this module and can be regenerated with `matlab -batch "probe_tgn_models('<out.json>')"`).
Nothing here is typed by hand:
the bank generator asserts MATLAB reproduces these delays, path counts and
fractional-delay filter geometry, and the Python packager verifies every exported
FIR against the saved path gains.

This module is shared by the bank generator, the dataset generator and the
analysis tooling. It does not import PyTorch.
"""
from __future__ import annotations

import json
from pathlib import Path

# Directory of the TGn A-F generators (1_dataset_generation/tgn_af). The probe file is
# looked up here; set RGBRN_TGN_PROBE to use a probe that was regenerated elsewhere.
CAMPAIGN = Path(__file__).resolve().parent
PROBE = Path(__import__("os").environ.get("RGBRN_TGN_PROBE") or (CAMPAIGN / "_probe_tgn_models.json"))

# Channel geometry shared with the frozen TGn-B paper recipe. Every profile is
# generated with exactly the same receiver-facing configuration as Model-B in
# the published pipeline, so a cross-profile difference is attributable to the
# delay profile only.
CHANNEL_PARAMETERS = {
    "SampleRate": 20_000_000,
    "NumTransmitAntennas": 1,
    "NumReceiveAntennas": 1,
    "TransmitReceiveDistance": 10,
    "EnvironmentalSpeed": 0,
    "CarrierFrequency": 5_250_000_000,
    "NormalizePathGains": True,
    "NormalizeChannelOutputs": False,
    "LargeScaleFadingEffect": "None",
    "RandomStream": "mt19937ar with seed",
    "ChannelFiltering": False,
    "NumSamples": 1,
    "OutputDataType": "double",
}

# Accepted receiver-domain samples per split, per TGn model. The mixed training
# arm therefore has 6 x 9000 = 54000 pairs, exactly the published TGn-B training
# budget; the combined test set has 6 x 2304 = 13824 pairs, exactly the published
# TGn-B test size. Val is 6 x 1152 = 6912, again the published val size.
ACCEPTED_PER_MODEL = {"train": 9000, "val": 1152, "test": 2304}
# Candidate banks are over-provisioned: the approximate receiver front end
# rejects candidates it cannot place a valid L-LTF window for. The published
# TGn-B campaign measured roughly 70 percent acceptance at 3x provisioning; 5x
# is used here because longer delay spreads tighten the window-validity rule.
CANDIDATE_FACTOR = 5

# Disjoint uint32 seed ranges per model/split. Model i uses
# train 610e6 + i*1e6, val 620e6 + i*1e6, test 630e6 + i*1e6.
SEED_BASE = {"train": 610_000_001, "val": 620_000_001, "test": 630_000_001}
SEED_STRIDE = 1_000_000
CHUNK_SIZE = 8192

# Propagation dataset generation randomness (noise draws and waveform choice).
DATASET_SEED = 20261123
SNR_GRID = tuple(range(0, 41, 5))


def _load_probe():
    payload = json.loads(PROBE.read_text(encoding="utf-8"))
    models = {}
    for row in payload["models"]:
        letter = row["letter"]
        delays = row["path_delays_seconds"]
        gains = row["average_path_gains_db"]
        if not isinstance(delays, list):
            delays = [delays]
        if not isinstance(gains, list):
            gains = [gains]
        assert len(delays) == len(gains) == row["path_count"], letter
        models[letter] = dict(
            letter=letter,
            model="TGn-" + letter,
            delay_profile=row["matlab_profile"],
            profile="tgn_" + letter.lower(),
            path_count=int(row["path_count"]),
            filter_shape=[int(v) for v in row["filter_shape"]],
            filter_delay=int(row["filter_delay"]),
            path_delays_seconds=[float(v) for v in delays],
            average_path_gains_db=[float(v) for v in gains],
            rms_delay_spread_seconds=float(row["rms_delay_spread_seconds"]),
            rms_delay_spread_ns=float(row["rms_delay_spread_seconds"]) * 1e9,
            max_delay_seconds=float(row["max_delay_seconds"]),
            max_delay_ns=float(row["max_delay_seconds"]) * 1e9,
        )
    assert sorted(models) == list("ABCDEF"), sorted(models)
    return models


MODELS = _load_probe()
LETTERS = tuple("ABCDEF")


def model(letter):
    key = str(letter).upper()
    if key not in MODELS:
        raise KeyError(key)
    return MODELS[key]


def by_profile(profile):
    for spec in MODELS.values():
        if spec["profile"] == profile:
            return spec
    raise KeyError(profile)


def parameters_for(letter):
    spec = model(letter)
    return dict(
        SampleRate=CHANNEL_PARAMETERS["SampleRate"],
        DelayProfile=spec["delay_profile"],
        NumTransmitAntennas=CHANNEL_PARAMETERS["NumTransmitAntennas"],
        NumReceiveAntennas=CHANNEL_PARAMETERS["NumReceiveAntennas"],
        TransmitReceiveDistance=CHANNEL_PARAMETERS["TransmitReceiveDistance"],
        EnvironmentalSpeed=CHANNEL_PARAMETERS["EnvironmentalSpeed"],
        CarrierFrequency=CHANNEL_PARAMETERS["CarrierFrequency"],
        NormalizePathGains=CHANNEL_PARAMETERS["NormalizePathGains"],
        NormalizeChannelOutputs=CHANNEL_PARAMETERS["NormalizeChannelOutputs"],
        LargeScaleFadingEffect=CHANNEL_PARAMETERS["LargeScaleFadingEffect"],
        RandomStream=CHANNEL_PARAMETERS["RandomStream"],
        ChannelFiltering=CHANNEL_PARAMETERS["ChannelFiltering"],
        NumSamples=CHANNEL_PARAMETERS["NumSamples"],
        OutputDataType=CHANNEL_PARAMETERS["OutputDataType"],
    )


def expected_for(letter):
    spec = model(letter)
    return {
        "path_count": spec["path_count"],
        "filter_shape": spec["filter_shape"],
        "filter_delay": spec["filter_delay"],
        "path_delays_seconds": spec["path_delays_seconds"],
        "average_path_gains_db": spec["average_path_gains_db"],
    }


def bank_split_spec(letter, split, candidate_factor=CANDIDATE_FACTOR):
    if split not in ACCEPTED_PER_MODEL:
        raise KeyError(split)
    index = LETTERS.index(str(letter).upper())
    start = SEED_BASE[split] + index * SEED_STRIDE
    count = ACCEPTED_PER_MODEL[split] * int(candidate_factor)
    if start + count > 2**32:
        raise ValueError("seed interval exceeds uint32")
    return dict(name=split, count=count, seed_start=start)


if __name__ == "__main__":
    for letter in LETTERS:
        spec = model(letter)
        print(spec["model"], "paths=%d" % spec["path_count"],
              "filter=%sx%s" % tuple(spec["filter_shape"]),
              "delay=%d" % spec["filter_delay"],
              "rms=%.3fns" % spec["rms_delay_spread_ns"],
              "max=%.0fns" % spec["max_delay_ns"],
              "profile=" + spec["profile"])
