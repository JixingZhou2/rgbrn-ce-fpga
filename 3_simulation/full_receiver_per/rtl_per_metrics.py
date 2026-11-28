"""PER and payload BER from the full-receiver testbench record stream.

The full-receiver testbench used by run_rtl_per.py writes one 64-bit event per
line to 'model_records.txt':

    {kind[3:0], reserved[3:0], timestamp[23:0], payload[31:0]}

kind 1 = received PSDU byte (payload[23:16] = zero-based byte index,
payload[7:0] = data byte), kind 2 = FCS event (payload[8] = pass flag,
payload[31:16] = signaled PSDU length), kind 3 = packet header, kind 4 =
PHY length, kind 5 = CSI, kind 7 = preamble edge, kind 15 = final END record
whose payload is the consumed input-sample count.

The analyze_case function converts these events into the four textual logs
expected by the retained paper metric code (system_error_metrics, copied from
the paper repository) and evaluates the transmitted packet slots of a packet
manifest.  A packet counts as a success only when a uniquely matched header,
the exact PSDU and a passing FCS are all observed; missing detections count as
errors.  BER is reported only for payload bits that can be uniquely indexed in
the received PSDU (missing bits are never imputed as zero errors).
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
from collections import defaultdict
from pathlib import Path

import system_error_metrics as sem

BAD_LOG = re.compile(r'(?im)^\s*(?:ERROR:|FATAL:)|TB-SYS-(?:TIMEOUT|DONE-WITH-ERRORS)|BFM_ERR')
RECORD_TYPES = {1, 2, 3, 4, 5, 7, 15}


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _text(path: Path) -> str:
    path = Path(path)
    _require(path.is_file(), 'Missing simulation output: ' + str(path))
    return path.read_text(encoding='utf-8-sig', errors='strict')


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _records(path: Path) -> list:
    """Parse and validate the packed 64-bit event stream (one final END)."""
    records = []
    for line_number, line in enumerate(_text(path).splitlines(), 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        _require(re.fullmatch(r'[0-9a-fA-F]{16}', line.strip()) is not None,
                 'Malformed 64-bit record ' + str(path) + ':' + str(line_number))
        value = int(line.strip(), 16)
        kind, timestamp, payload = value >> 60, (value >> 32) & 0xFFFFFF, value & 0xFFFFFFFF
        _require(kind in RECORD_TYPES and (value >> 56) & 15 == 0,
                 'Invalid record type/reserved bits ' + str(path) + ':' + str(line_number))
        reserved = {1: 0xFF00, 2: 0xFE, 3: 0xE0, 4: 0x7E000000, 7: 0xFFFC}.get(kind, 0)
        _require(payload & reserved == 0,
                 'Invalid payload reserved bits ' + str(path) + ':' + str(line_number))
        records.append((kind, timestamp, payload))
    _require(records and records[-1][0] == 15 and sum(r[0] == 15 for r in records) == 1,
             'Record stream must contain exactly one final END: ' + str(path))
    sample_count = records[-1][2]
    _require(0 < sample_count < (1 << 24) and records[-1][1] == sample_count,
             'Invalid END sample count: ' + str(path))
    previous = {}
    for kind, timestamp, payload in records:
        _require(timestamp <= sample_count, 'Event timestamp after END: ' + str(path))
        _require(timestamp >= previous.get(kind, -1),
                 'Record order reversed within type ' + str(kind) + ': ' + str(path))
        previous[kind] = timestamp
        if kind == 7:
            _require(payload & 3, 'SYNC record has no edge: ' + str(path))
    return records


def _by_type(records):
    grouped = defaultdict(list)
    for kind, timestamp, payload in records:
        grouped[kind].append((timestamp, payload))
    return grouped


def _completed(case: Path) -> str:
    log = _text(Path(case) / 'simulate.log')
    finished = 'TB-FULL-DONE' in log or ('$finish called' in log and 'TB-FULL-' not in log)
    failed = BAD_LOG.search(log) or re.search(r'TB-FULL-(?:TIMEOUT|ERROR|DONE-WITH-ERRORS)', log)
    _require(finished and not failed,
             'Simulation did not complete successfully; do not count it as packet loss')
    return log


def analyze_case(case_dir, packet_manifest, *, records_file='model_records.txt',
                 bootstrap_replicates=0, seed=1):
    """Measure every transmitted slot and conditionally indexed payload-bit errors.

    packet_manifest is either a path or a parsed manifest dict in the retained
    paper format (packets with packet_id, slot_start_sample, slot_end_sample,
    mcs, payload_hex and psdu_hex; optional stride_samples, sample_count).
    """
    case = Path(case_dir)
    record_path = Path(records_file)
    if not record_path.is_absolute():
        record_path = case / record_path
    _completed(case)
    records = _records(record_path)
    if isinstance(packet_manifest, (str, Path)):
        manifest = json.loads(Path(packet_manifest).read_text(encoding='utf-8-sig'))
        truth_sha = _sha(packet_manifest)
    else:
        manifest = packet_manifest
        truth_sha = hashlib.sha256(json.dumps(manifest, sort_keys=True, allow_nan=False)
                                   .encode('utf-8')).hexdigest()
    _require(isinstance(manifest, dict) and isinstance(manifest.get('packets'), list),
             'TX truth must contain a packets list')
    tx_count = len(manifest['packets'])
    _require(tx_count > 0, 'tx_count must be a positive integer from TX truth')
    _require(type(manifest.get('tx_count', tx_count)) is int and
             manifest.get('tx_count', tx_count) == tx_count,
             'Declared tx_count differs from the TX truth packet list')
    _require(max(int(p['slot_end_sample']) for p in manifest['packets']) <= records[-1][2],
             'Simulation ended before all transmitted slots completed')
    if 'sample_count' in manifest:
        _require(type(manifest['sample_count']) is int and
                 manifest['sample_count'] == records[-1][2],
                 'TX truth sample_count differs from the completed IQ stream')
    logs = {name: [] for name in ('packet_header_out.txt', 'data_byte_out.txt',
                                  'fcs_out.txt', 'long_preamble_detected.txt')}
    for kind, timestamp, value in records:
        if kind == 1:
            logs['data_byte_out.txt'].append(f'{timestamp} {value >> 16} {value & 255:02x}')
        elif kind == 2:
            logs['fcs_out.txt'].append(f'{timestamp} {value & 1}')
        elif kind == 3:
            rate, flags = value >> 24, value & 31
            valid = int(bool(flags & 1) and not bool(flags & 6))
            logs['packet_header_out.txt'].append(
                f'{timestamp} {valid} {(value >> 8) & 0xffff} {rate & 127} '
                f'{int(bool(rate & 128))} {rate}')
        elif kind == 7 and value & 2:
            logs['long_preamble_detected.txt'].append(f'{timestamp} 1')
    temp_root = Path(tempfile.gettempdir()).resolve()
    with tempfile.TemporaryDirectory(prefix='rtl_per_metrics_') as name:
        adapted = Path(name).resolve()
        _require(adapted.is_relative_to(temp_root), 'Unexpected temporary metrics directory')
        for filename, lines in logs.items():
            (adapted / filename).write_text('\n'.join(lines) + ('\n' if lines else ''),
                                            encoding='ascii')
        result = sem.analyze_case(adapted, manifest, bootstrap_replicates=bootstrap_replicates,
                                  seed=seed)
    aggregate, rows = result['aggregate'], result['per_packet']
    aggregate.update(
        tx_count=tx_count,
        missed_packets=sum(not row['detected'] for row in rows),
        unmatched_packets=sum(row['detected'] and
                              (not row['header_ok'] or row['duplicate_byte_indices'])
                              for row in rows),
        incomplete_packets=sum(row['header_ok'] and not row['psdu_complete'] for row in rows),
        ambiguous_fcs_slots=sum(row['observed_fcs_events'] > 1 for row in rows),
        unobserved_payload_bits=aggregate['payload_transmitted_bits'] -
                                aggregate['payload_observed_bits'],
        conditional_payload_ber=aggregate['payload_ber'],
        raw_fcs_events=sum(kind == 2 for kind, _, _ in records),
        raw_fcs_ok=sum(value & 1 for kind, _, value in records if kind == 2))
    for row in rows:
        row['ber_available'] = row['payload_observed_bits'] > 0
        row['ber_condition'] = 'conditional_on_uniquely_indexed_observed_payload_bits'
    result['diagnostics'].update(
        parser='system_error_metrics.analyze_case',
        records_file=str(record_path.resolve()),
        records_sha256=_sha(record_path),
        packet_manifest_sha256=truth_sha,
        sample_count=records[-1][2],
        simulation_completion_verified_by='TB-FULL-DONE and the final END record',
        raw_fcs_pass_rate_is_not_ber=True,
        slot_association_limitation=('TX slots must include receiver latency; slot '
                                     'isolation/guard is supplied by the campaign input'))
    return result
