"""Check all seven RTL residual blocks using independent Python integers.

Input records: frame map bin packed_hex, with channel 0 in the low 24 bits.
Map 0 is the RTL stem result; maps 1..7 are complete residual-block outputs.
This checker deliberately does not call C++, torch, or any RTL model helper.
It verifies the binary body from the observed stem boundary, not frontend
normalization, SNR/gating, final bn_out/head, or cycle-level scheduling.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re

DILATIONS = ((1, 2, 3, 4, 6, 8, 11, 16), (2, 3, 4, 6, 8, 10, 14, 16))
FORMATS = {
    'bnn_weights.mem': (2688, 64),
    'bnn_rsign.mem': (896, 16),
    'bnn_rprelu.mem': (896, 48),
    'bnn_affine.mem': (960, 36),
}


def signed(value: int, width: int) -> int:
    value &= (1 << width) - 1
    return value - (1 << width) if value & (1 << (width - 1)) else value


def saturate24(value: int) -> int:
    return min(8388607, max(-8388608, value))


def read_mem(path: Path, count: int, width: int) -> list[int]:
    words: dict[int, int] = {}
    address = 0
    for line_number, raw in enumerate(path.read_text(encoding='ascii').splitlines(), 1):
        line = raw.split('//', 1)[0]
        for token in line.split():
            if token.startswith('@'):
                if not re.fullmatch(r'@[0-9A-Fa-f]+', token):
                    raise ValueError(f'{path}:{line_number}: invalid address {token!r}')
                address = int(token[1:], 16)
                continue
            if not re.fullmatch(r'[0-9A-Fa-f]+', token):
                raise ValueError(f'{path}:{line_number}: invalid hex word {token!r}')
            value = int(token, 16)
            if value >= 1 << width or address >= count or address in words:
                raise ValueError(f'{path}:{line_number}: duplicate/out-of-range address or {width}-bit value at {address}')
            words[address] = value
            address += 1
    if set(words) != set(range(count)):
        raise ValueError(f'{path}: expected each of {count} words exactly once; found {len(words)}')
    return [words[n] for n in range(count)]


def load_parameters(directory: Path) -> dict[str, list[int]]:
    return {name: read_mem(directory / name, count, width)
            for name, (count, width) in FORMATS.items()}


def block(source: list[list[int]], block_id: int,
          parameters: dict[str, list[int]]) -> list[list[int]]:
    if not 0 <= block_id < 7:
        raise ValueError('block_id must be 0..6')
    if len(source) != 64 or any(len(column) != 64 for column in source):
        raise ValueError('source must contain 64 bins of 64 channels')
    if any(not -8388608 <= value <= 8388607 for column in source for value in column):
        raise ValueError('source values must be signed 24-bit integers')
    weights = parameters['bnn_weights.mem']
    thresholds = parameters['bnn_rsign.mem']
    affines = parameters['bnn_affine.mem']
    activations = parameters['bnn_rprelu.mem']
    current = source
    for half in range(2):
        layer = block_id * 2 + half
        sign_words = [sum((value >= signed(thresholds[layer * 64 + c], 16)) << c
                          for c, value in enumerate(column)) for column in current]
        result = [[0] * 64 for _ in range(64)]
        for c in range(64):
            index = layer * 64 + c
            dilation = DILATIONS[half][c // 8]
            kernel = weights[index * 3:index * 3 + 3]
            scale, bias = signed(affines[index] >> 16, 20), signed(affines[index], 16)
            gamma = signed(activations[index] >> 32, 16)
            zeta, slope = signed(activations[index] >> 16, 16), signed(activations[index], 16)
            for n in range(64):
                p = sum(64 - 2 * (sign_words[(n + (tap - 1) * dilation) % 64] ^ kernel[tap]).bit_count()
                        for tap in range(3))
                # BN intentionally wraps to 24 bits; saturation starts at the
                # residual add and RPReLU, matching the fixed-point contract.
                z = signed((scale * p + bias * 64 + 32) >> 6, 24)
                u = saturate24(source[n][c] + z) if half else z
                shifted = u - gamma
                activated = shifted if shifted > 0 else (shifted * slope + 1024) >> 11
                result[n][c] = saturate24(activated + zeta)
        current = result
    return current


def read_maps(path: Path) -> dict[int, dict[int, list[list[int]]]]:
    records: dict[tuple[int, int, int], list[int]] = {}
    for line_number, raw in enumerate(path.read_text(encoding='ascii').splitlines(), 1):
        text = raw.strip()
        if not text or text.startswith('#'):
            continue
        fields = text.split()
        if len(fields) != 4:
            raise ValueError(f'{path}:{line_number}: expected frame map bin packed_hex')
        if not all(re.fullmatch(r'[0-9]+', token) for token in fields[:3]):
            raise ValueError(f'{path}:{line_number}: frame/map/bin must be nonnegative integers')
        frame, map_id, n = map(int, fields[:3])
        if map_id > 7 or n > 63 or not re.fullmatch(r'[0-9A-Fa-f]{1,384}', fields[3]):
            raise ValueError(f'{path}:{line_number}: invalid map/bin or 1536-bit hexadecimal column')
        key = frame, map_id, n
        if key in records:
            raise ValueError(f'{path}:{line_number}: duplicate column {key}')
        word = int(fields[3], 16)
        records[key] = [signed(word >> (24 * c), 24) for c in range(64)]
    if not records:
        raise ValueError(f'{path}: no map records')
    frames = sorted({key[0] for key in records})
    required = {(frame, m, n) for frame in frames for m in range(8) for n in range(64)}
    missing = sorted(required - set(records))
    if missing:
        raise ValueError(f'{path}: {len(missing)} missing columns; first {missing[:8]}')
    return {frame: {m: [records[frame, m, n] for n in range(64)] for m in range(8)} for frame in frames}


def check(params: Path, maps: Path, expected_frames: int | None = None) -> dict:
    parameters = load_parameters(params)
    observed = read_maps(maps)
    if expected_frames is not None and (expected_frames < 1 or set(observed) != set(range(expected_frames))):
        raise ValueError(f'Expected frame tags 0..{expected_frames - 1}; found {sorted(observed)}')
    results, examples = [], []
    total_errors = 0
    for frame in sorted(observed):
        expected = observed[frame][0]
        for b in range(7):
            expected = block(expected, b, parameters)
            errors = 0
            for n in range(64):
                for c in range(64):
                    actual = observed[frame][b + 1][n][c]
                    if actual != expected[n][c]:
                        errors += 1
                        if len(examples) < 20:
                            examples.append({'frame': frame, 'block': b, 'bin': n, 'channel': c,
                                             'actual': actual, 'expected': expected[n][c]})
            total_errors += errors
            results.append({'frame': frame, 'block': b, 'map': b + 1, 'values': 4096,
                            'mismatches': errors, 'status': 'PASS' if not errors else 'FAIL'})
    files = [maps] + [params / name for name in FORMATS]
    return {'status': 'PASS' if not total_errors else 'FAIL',
            'reference': 'independent_python_integer_residual_body',
            'scope': 'Observed RTL map0 is the input; all 7 blocks are recomputed sequentially. Frontend, SNR, final bn_out/head, scheduling and timing are outside this check.',
            'frames': len(observed), 'frame_tags': sorted(observed), 'blocks_per_frame': 7,
            'compared_values': len(observed) * 7 * 4096, 'mismatches': total_errors,
            'results': results, 'mismatch_examples': examples,
            'sources': {str(p.resolve()): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--params', type=Path, required=True)
    parser.add_argument('--maps', type=Path, required=True)
    parser.add_argument('--expected-frames', type=int)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    try:
        result = check(args.params.resolve(), args.maps.resolve(), args.expected_frames)
    except (ValueError, OSError) as exc:
        result = {'status': 'FAIL', 'error': str(exc)}
    text = json.dumps(result, ensure_ascii=True, indent=2) + '\n'
    if args.output:
        if args.output.exists():
            parser.error(f'refusing to overwrite {args.output}')
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding='utf-8')
    print(json.dumps({key: value for key, value in result.items() if key not in {'results', 'sources'}}, ensure_ascii=True))
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    raise SystemExit(main())
