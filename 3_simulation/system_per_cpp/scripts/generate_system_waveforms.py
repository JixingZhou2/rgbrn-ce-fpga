"""Generate fresh MATLAB WLAN waveforms and transmitter bit truth for system tests.

The default three templates are clean preflight inputs, not BER/PER results.
Each custom packet may provide payload_hex or payload_length. Generated payloads
are independently and reproducibly seeded by (seed, packet_id), without relying
on a receiver's clean output as transmitter truth.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import re
import os
import shutil
import subprocess
import sys
import time
import zlib


ROOT = Path(__file__).resolve().parents[1]
# Repository adaptation: the reference stimulus is the retained openwifi HT-MCS7 capture shipped with the
# dataset stage (byte-identical to ht_mcs7_gi1_aggr0_len14_pre100_post200_openwifi.txt of the receiver test inputs).
DEFAULT_REFERENCE = ROOT.parents[1] / "1_dataset_generation" / "data_generation" / "reference_iq.txt"


def _default_matlab():
    """MATLAB executable from $MATLAB / $MATLAB_ROOT / $RGBRN_MATLAB (install dir or matlab.exe), else PATH."""
    for name in ("MATLAB", "MATLAB_ROOT", "RGBRN_MATLAB"):
        value = os.environ.get(name, "").strip().strip('"')
        if value:
            path = Path(value)
            if path.is_file():
                return str(path)
            for sub in ("bin/matlab.exe", "bin/matlab"):
                if (path / sub).is_file():
                    return str(path / sub)
    return shutil.which("matlab") or "matlab"      # the full path: generate_waveforms needs a file


def resolve_matlab(explicit=None):
    """--matlab (install directory or matlab.exe), else $MATLAB / $MATLAB_ROOT / $RGBRN_MATLAB or PATH
    (tools/repo_root.py, which reports a variable that names no MATLAB when another one is used).  Called before any
    output directory is made; a value that names no MATLAB is an error."""
    tools = ROOT.parents[1] / "tools"
    if str(tools) not in sys.path:
        sys.path.append(str(tools))
    import repo_root
    return str(repo_root.resolve_matlab(explicit))


DEFAULT_MATLAB = _default_matlab()
MATLAB_FUNCTION = ROOT / "paper_experiments/system_waveforms.m"


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def lsb_bits(data):
    return [(value >> bit) & 1 for value in data for bit in range(8)]


def payload_for_packet(seed, packet_id, length):
    if not isinstance(length, int) or not 1 <= length <= 65531:
        raise ValueError("payload_length must be an integer from 1 to 65531")
    token = f"system-payload-v1\0{int(seed)}\0{packet_id}".encode("utf-8")
    rng = random.Random(int.from_bytes(hashlib.sha256(token).digest(), "big"))
    return bytes(rng.getrandbits(8) for _ in range(length))


def packet_truth(packet, seed):
    packet_id = str(packet["packet_id"])
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", packet_id):
        raise ValueError("packet_id must contain only letters, digits, underscore or hyphen")
    mcs = packet["mcs"]
    if not isinstance(mcs, int) or isinstance(mcs, bool) or mcs not in range(8):
        raise ValueError("This single-stream generator requires integer MCS 0 through 7")
    if "payload_hex" in packet:
        payload = bytes.fromhex(packet["payload_hex"])
        source = "explicit payload_hex"
        if not 1 <= len(payload) <= 65531:
            raise ValueError("payload length must be 1..65531 bytes")
    else:
        payload = payload_for_packet(seed, packet_id, packet.get("payload_length", 124))
        source = "SHA256(seed, packet_id) seeded Python MT19937 byte draws; system-payload-v1"
    fcs = zlib.crc32(payload).to_bytes(4, "little")
    psdu = payload + fcs
    return {
        "packet_id": packet_id, "waveform_id": packet_id, "mcs": mcs, "seed": int(seed),
        "bits_per_subcarrier": [1, 2, 2, 4, 4, 6, 6, 6][mcs],
        "payload_source": source, "payload_length_bytes": len(payload),
        "psdu_length_bytes": len(psdu), "payload_hex": payload.hex(),
        "fcs_hex": fcs.hex(), "psdu_hex": psdu.hex(),
        "payload_bytes": list(payload), "fcs_bytes": list(fcs), "psdu_bytes": list(psdu),
        "payload_bits_lsb_first": lsb_bits(payload),
        "fcs_bits_lsb_first": lsb_bits(fcs), "psdu_bits_lsb_first": lsb_bits(psdu),
        "fcs_definition": "zlib.crc32(payload), serialized least-significant byte first",
        "bit_order": "least-significant bit first within each byte",
        "truth_scope": "transmitted PSDU/payload/FCS; not interleaved coded pre-FEC bits",
        "psdu_sha256": hashlib.sha256(psdu).hexdigest(),
    }


def read_reference(path):
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    if not lines or len(lines[0].split()) <= 2:
        raise ValueError("Reference must start with an openwifi stimulus header")
    header = lines[0]
    energy, active, total = 0, 0, 0
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line.split()
        if len(fields) != 2:
            raise ValueError("Malformed reference I/Q row")
        i, q = map(int, fields)
        if not (-32768 <= i <= 32767 and -32768 <= q <= 32767):
            raise ValueError("Reference I/Q does not fit signed INT16")
        power = i * i + q * q
        if power:
            energy += power
            active += 1
        total += 1
    if not active:
        raise ValueError("Reference has no active samples")
    return {"path": str(Path(path).resolve()), "sha256": sha256_file(path),
            "header": header, "samples": total, "active_samples": active,
            "active_rms": math.sqrt(energy / active),
            "rms_definition": "sqrt(mean(I^2+Q^2)) over nonzero complex reference samples"}


def default_packets():
    return [{"packet_id": "short_mcs7", "mcs": 7, "payload_hex": bytes(range(10)).hex()},
            {"packet_id": "long_mcs7", "mcs": 7, "payload_length": 124},
            {"packet_id": "long_mcs0", "mcs": 0, "payload_length": 124}]


def write_json(path, value):
    with Path(path).open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def generate_waveforms(out_dir, *, matlab=DEFAULT_MATLAB,
                       reference=DEFAULT_REFERENCE, seed=20261005, packets=None,
                       timeout=1800):
    out = Path(out_dir).resolve()
    if out.exists():
        raise FileExistsError(f"Output already exists: {out}")
    matlab = Path(matlab).resolve()
    if not matlab.is_file():
        raise FileNotFoundError(matlab)
    reference_info = read_reference(reference)
    truth = [packet_truth(packet, seed) for packet in (default_packets() if packets is None else packets)]
    if not truth or len({p['packet_id'] for p in truth}) != len(truth):
        raise ValueError("Provide a nonempty packet list with distinct packet_id values")
    request = {
        "schema_version": 1, "out_dir": str(out), "seed": int(seed),
        "reference": reference_info, "sample_rate_hz": 20_000_000,
        "channel_bandwidth": "CBW20", "guard_interval": "Long", "aggregated_mpdu": False,
        "num_transmit_antennas": 1, "num_space_time_streams": 1,
        "scrambler_initialization": 93, "window_transition_time_seconds": 1e-7,
        "pre_samples": 100, "post_samples": 200, "packets": truth,
        "scope": "Clean WLAN transmitter templates for receiver preflight; no channel or noise added",
    }
    out.mkdir(parents=True)
    write_json(out / "request.json", request)
    for packet in truth:
        write_json(out / f"{packet['packet_id']}_truth.json", packet)
    quote = lambda s: str(s).replace("'", "''")
    expression = f"addpath('{quote(MATLAB_FUNCTION.parent.as_posix())}'); system_waveforms('{quote((out / 'request.json').as_posix())}');"
    command = [str(matlab), "-batch", expression]
    started = time.time()
    status, failure, returncode = "failed", None, None
    try:
        with (out / "matlab.stdout.log").open("x", encoding="utf-8") as stdout, (out / "matlab.stderr.log").open("x", encoding="utf-8") as stderr:
            process = subprocess.run(command, cwd=ROOT, stdout=stdout, stderr=stderr,
                                     timeout=timeout, check=False)
        returncode = process.returncode
        if returncode:
            raise RuntimeError(f"MATLAB exited {returncode}; see {out / 'matlab.stdout.log'} and matlab.stderr.log")
        generated = json.loads((out / "matlab_generation.json").read_text(encoding="utf-8"))
        records = generated.get("packets", [])
        if isinstance(records, dict):
            records = [records]
        if {p["packet_id"] for p in records} != {p["packet_id"] for p in truth}:
            raise RuntimeError("MATLAB output packet identities differ from request")
        for packet in records:
            if packet["clipped_scalar_count"] != 0:
                raise RuntimeError(f"Noiseless waveform clipped for {packet['packet_id']}")
            for suffix in ("_iq.txt", "_waveform.mat"):
                if not (out / f"{packet['packet_id']}{suffix}").is_file():
                    raise RuntimeError(f"Missing MATLAB output for {packet['packet_id']}")
        status = "completed"
    except Exception as exc:
        failure = str(exc)
    manifest = {
        "schema_version": 1, "status": status, "failure": failure,
        "scope": request["scope"], "seed": int(seed), "reference": reference_info,
        "command": command, "matlab_executable": str(matlab), "returncode": returncode,
        "started_unix_seconds": started, "elapsed_seconds": time.time() - started,
        "source_hashes": {str(Path(__file__).resolve()): sha256_file(__file__),
                          str(MATLAB_FUNCTION): sha256_file(MATLAB_FUNCTION)},
        "artifacts": {p.name: sha256_file(p) for p in sorted(out.iterdir()) if p.is_file()},
        "packet_ids": [p["packet_id"] for p in truth],
    }
    if status == "completed":
        manifest["matlab"] = generated
        by_id = {packet["packet_id"]: packet for packet in truth}
        manifest["packets"] = [dict(by_id[record["packet_id"]], **{
            key: value for key, value in record.items() if key != "packet_id"
        }, n_samples=record["samples_total"]) for record in records]
    write_json(out / "manifest.json", manifest)
    if failure:
        raise RuntimeError(failure)
    return manifest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, help="new output directory, never overwritten")
    parser.add_argument("--matlab", default=None, help="MATLAB install directory or matlab.exe (default: $MATLAB / PATH)")
    parser.add_argument("--reference", default=str(DEFAULT_REFERENCE))
    parser.add_argument("--seed", type=int, default=20261005)
    parser.add_argument("--request", "--request-json", dest="request_json", help="optional packet list, or object with packets list; packet_id/mcs/payload_hex or payload_length")
    parser.add_argument("--timeout", type=float, default=1800)
    args = parser.parse_args(argv)
    try:
        args.matlab = resolve_matlab(args.matlab)
    except RuntimeError as exc:
        print(f"SYSTEM-WAVEFORMS-ERROR: {exc}", file=sys.stderr)
        return 1
    packets = None
    if args.request_json:
        packets = json.loads(Path(args.request_json).read_text(encoding="utf-8-sig"))
        if isinstance(packets, dict):
            packets = packets["packets"]
    try:
        result = generate_waveforms(args.out, matlab=args.matlab, reference=args.reference,
                                    seed=args.seed, packets=packets, timeout=args.timeout)
    except Exception as exc:
        print(f"SYSTEM-WAVEFORMS-ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({"status": result["status"], "out_dir": str(Path(args.out).resolve()),
                      "packet_ids": result["packet_ids"], "elapsed_seconds": result["elapsed_seconds"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
