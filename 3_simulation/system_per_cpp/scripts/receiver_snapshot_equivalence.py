"""PROPOSAL ONLY: strict comparison of relocated receiver snapshots.

No receiver, configuration or data is modified. Only the single declared
CE_DATA_DIR string in source/verilog/cosim_defs.v may encode the backend's
different absolute location. Every other declared byte must remain identical.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re

WORK_MIFS = frozenset(('atan_lut.mif', 'deinter_lut.mif', 'rot_lut.mif'))
COSIM_KEY = 'source/verilog/cosim_defs.v'
MACRO = re.compile(rb'(?m)^`define CE_DATA_DIR "([^"\r\n]+)"(?=\r?$)')


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _inventory(manifest, worker):
    raw_root = Path(worker)
    if not raw_root.is_absolute() or '..' in raw_root.parts:
        raise ValueError('Backend root must be absolute without traversal')
    root = raw_root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError('Backend root is not a directory')
    rows = manifest.get('sources')
    if not isinstance(rows, list) or not rows:
        raise ValueError('Receiver source evidence is empty')
    result, seen_paths, seen_keys = {}, set(), set()
    for row in rows:
        raw = Path(row['snapshot'])
        if not raw.is_absolute() or '..' in raw.parts:
            raise ValueError('Snapshot path must be absolute without traversal')
        path = raw.resolve(strict=True)
        # A junction/symlink must not silently re-map a declared snapshot.
        if str(path).casefold() != str(raw.absolute()).casefold():
            raise ValueError('Snapshot is redirected from its declared path')
        if not path.is_file() or not path.is_relative_to(root):
            raise ValueError('Snapshot is not a file within its own backend')
        relative = path.relative_to(root)
        parts = relative.parts
        allowed_source = len(parts) >= 2 and parts[0] == 'source'
        allowed_work = len(parts) == 2 and parts[0] == 'work' and parts[1] in WORK_MIFS
        if not (allowed_source or allowed_work):
            raise ValueError('Only source files and the three fixed work MIFs are allowed')
        key = relative.as_posix()
        if key.casefold() in seen_keys or str(path).casefold() in seen_paths:
            raise ValueError('Duplicate or colliding receiver snapshot path')
        seen_keys.add(key.casefold()); seen_paths.add(str(path).casefold())
        data = path.read_bytes()
        actual = _digest(data)
        declared = row.get('snapshot_sha256')
        if not isinstance(declared, str) or not re.fullmatch(r'[0-9a-f]{64}', declared) or actual != declared:
            raise ValueError('Receiver source hash differs from its frozen manifest')
        result[key] = {'path': str(path), 'sha256': actual, 'data': data}
    required = {COSIM_KEY, *('work/' + name for name in WORK_MIFS)}
    if not required <= result.keys():
        raise ValueError('Missing required cosim definitions or fixed work MIF')
    return root, result


def _normalized_cosim(data, root):
    # Exactly one identifier and exactly this directive syntax are allowed.
    if len(re.findall(rb'\bCE_DATA_DIR\b', data)) != 1:
        raise ValueError('Exactly one CE_DATA_DIR declaration is required')
    matches = list(MACRO.finditer(data))
    if len(matches) != 1:
        raise ValueError('Unexpected CE_DATA_DIR directive syntax')
    match = matches[0]
    expected = ((root / 'source' / 'verilog').as_posix() + '/').encode('utf-8')
    if match.group(1) != expected:
        raise ValueError('CE_DATA_DIR is not the exact declared backend source/verilog mapping')
    # Replace only path bytes, retaining every other byte, including whitespace.
    value_start, value_stop = match.span(1)
    return data[:value_start] + b'<backend>/source/verilog/' + data[value_stop:]


def compare_receiver_snapshot_sources(old, new, old_worker, new_worker):
    """Read-only relocation equivalence, with original hashes retained in evidence."""
    old_root, a = _inventory(old, old_worker)
    new_root, b = _inventory(new, new_worker)
    if set(a) != set(b):
        raise ValueError('Receiver snapshot inventories differ or contain missing files')
    literal, cosim = 0, None
    for key in sorted(a):
        if key == COSIM_KEY:
            left = _normalized_cosim(a[key]['data'], old_root)
            right = _normalized_cosim(b[key]['data'], new_root)
            if left != right:
                raise ValueError('cosim_defs.v differs beyond the unique CE_DATA_DIR path')
            cosim = dict(relative_path=key, old_sha256=a[key]['sha256'], new_sha256=b[key]['sha256'],
                         normalized_sha256=_digest(left),
                         permitted_difference='Only the exact backend/source/verilog/ CE_DATA_DIR string')
        else:
            if a[key]['sha256'] != b[key]['sha256']:
                raise ValueError('Receiver source bytes differ: ' + key)
            literal += 1
    return dict(passed=True, compared_snapshot_files=len(a), identical_byte_files=literal,
                fixed_work_mifs=sorted(WORK_MIFS), normalized_cosim=cosim,
                old_snapshot_sha256={key: row['sha256'] for key, row in sorted(a.items())},
                new_snapshot_sha256={key: row['sha256'] for key, row in sorted(b.items())},
                scope='Read-only proposal check; no source, configuration, receiver output or data was changed')
