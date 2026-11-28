"""Freeze channel-first RTL, parameters and generated BMG files for a build."""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
from cf2_shared_config import (ARCHITECTURE,DEFAULT_ENGINE_PE,ENGINE_OWNERS,
    engine_config,selected_rtl,require_grouped_sources)


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--params', type=Path, help='Directory containing the six selected model parameter MEM files')
    parser.add_argument('--spatial-lanes', type=int, choices=(2,), default=2)
    parser.add_argument('--engine-pe', type=engine_config, default=list(DEFAULT_ENGINE_PE))
    args = parser.parse_args()
    root, out = args.root.resolve(), args.out.resolve()
    if root.name != 'channel_first' or root.parent.name != 'openwifi-hw-cf2r2':
        raise RuntimeError('Expected independent CF2 source tree openwifi-hw-cf2r2/channel_first')
    architecture_sources = require_grouped_sources(root)
    snapshot = out / 'source'
    snapshot.mkdir(parents=True, exist_ok=False)
    inputs = [(path,snapshot/path.relative_to(root)) for path in selected_rtl(root)]
    inputs += [(path,snapshot/path.relative_to(root)) for path in (root/'ip').rglob('*') if path.is_file()]
    parameters = (args.params or root.parent / 'ip/openofdm_rx/verilog/bnn_params').resolve()
    memory_names = ('bnn_affine.mem', 'bnn_fp_layers.mem', 'bnn_rprelu.mem',
                    'bnn_rsign.mem', 'bnn_snr.mem', 'bnn_weights.mem')
    memories = [parameters / name for name in memory_names]
    missing = [str(path) for path in memories if not path.is_file()]
    if missing:
        raise RuntimeError('Missing selected model parameter memories: ' + ', '.join(missing))
    inputs += [(path, snapshot / 'params' / path.name) for path in memories]
    inputs += [(root / 'scripts' / name, snapshot / 'scripts' / name)
               for name in ('build.tcl', 'capture_build_sources.py', 'cf2_shared_config.py')]
    rows = []
    for source, target in inputs:
        before = source.stat()
        digest = sha(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or sha(target) != digest:
            raise RuntimeError('Source changed during capture: ' + str(source))
        rows.append({'source': str(source), 'snapshot': str(target), 'bytes': before.st_size,
                     'source_sha256': digest})
    # Set only the private header; this avoids absolute paths back to either
    # original RTL project and preserves the canonical definitions unchanged.
    header = snapshot / 'rtl/arithmetic/ce_core_rtl_defs.vh'
    replacement = '`define CE_PARAM_DIR "' + (snapshot / 'params').as_posix() + '/"'
    content, count = re.subn(r'`define CE_PARAM_DIR "[^"]+"', replacement, header.read_text())
    if count != 2:
        raise RuntimeError('Unexpected CE_PARAM_DIR definition count')
    header.write_text(content, encoding='utf-8')
    for row in rows:
        row['snapshot_sha256'] = sha(Path(row['snapshot']))
        row['adapted'] = row['source_sha256'] != row['snapshot_sha256']
    document = {'captured_at': datetime.now(timezone.utc).isoformat(), 'root': str(root),
                'architecture': ARCHITECTURE, 'spatial_lanes': 2, 'banks_per_lane': True, 'engine_pe':args.engine_pe, 'engine_owners':ENGINE_OWNERS,
                'source_architecture': architecture_sources,
                'parameters_directory': str(parameters),
                'output': str(out), 'files': rows,
                'scope': 'Private RTL, all generated memory IP files, six parameter MEMs and build workflow; source can evolve independently after this capture.'}
    (out / 'source_manifest.json').write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
    print('CF-BUILD-SNAPSHOT: ' + str(len(rows)) + ' SHA256-verified inputs')


if __name__ == '__main__':
    main()
