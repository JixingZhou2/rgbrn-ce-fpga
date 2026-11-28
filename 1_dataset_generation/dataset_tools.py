"""Small utilities for dataset.npz files of the receiver-domain generators (NumPy only).

``digest``    print the file SHA-256 and the *array digest* of dataset files.
              The array digest hashes every array (name, dtype, shape, bytes) except the free-form
              ``metadata_json`` string. A dataset generated on another machine carries other file
              paths in its metadata, so its file SHA-256 differs even when all arrays are identical;
              the array digest is the quantity to compare (``reference_hashes.json`` lists the
              digests of the datasets behind the paper).
``portable``  rewrite a dataset into a release asset: arrays untouched, every workstation path in
              ``metadata_json`` replaced through tools/scrub_paths.py (``--map`` rewrites a research
              workspace sub-path to a repository-relative one). Prints both digests of the result.
``compare``   compare two dataset files array by array (exact equality, otherwise the maximum
              absolute difference); exit status 1 when any array differs.

    python -B 1_dataset_generation/dataset_tools.py digest work/data/test/dataset.npz
    python -B 1_dataset_generation/dataset_tools.py compare work/data/test/dataset.npz downloaded/test/dataset.npz
    python -B 1_dataset_generation/dataset_tools.py portable SRC.npz DST.npz --map results/x/channel_bank=work/channel_bank
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve()
sys.path.insert(0, str(next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"))
import scrub_paths  # noqa: E402

META = "metadata_json"


def file_sha256(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def array_digest(path):
    """SHA-256 over (name, dtype, shape, bytes) of every array except metadata_json, in name order."""
    h = hashlib.sha256()
    with np.load(path, allow_pickle=False) as archive:
        for name in sorted(n for n in archive.files if n != META):
            a = np.ascontiguousarray(archive[name])
            h.update(("%s|%s|%s\n" % (name, a.dtype.str, a.shape)).encode())
            h.update(a.tobytes())
    return h.hexdigest()


def portable(src, dst, maps=(), note=None):
    src, dst = Path(src), Path(dst)
    if dst.exists():
        raise SystemExit("refusing to overwrite " + str(dst))
    scrubber = scrub_paths.Scrubber(maps=list(maps))
    with np.load(src, allow_pickle=False) as archive:
        payload = {n: archive[n] for n in archive.files if n != META}
        text = str(archive[META].item())
    new_text, subs = scrubber.scrub_text(text, json_mode=True)
    meta = json.loads(new_text)
    if note:
        meta["portable_asset"] = note
    new_text = json.dumps(meta, sort_keys=True, allow_nan=False)
    if scrubber.find_violations(new_text, json_mode=True):
        raise SystemExit("private strings remain in the metadata of " + str(src))
    payload[META] = np.array(new_text)
    dst.parent.mkdir(parents=True, exist_ok=True)
    with dst.open("xb") as stream:
        np.savez_compressed(stream, **payload)
    if array_digest(dst) != array_digest(src):
        dst.unlink()
        raise SystemExit("array digest changed while rewriting the metadata (should be impossible)")
    return len(subs)


def compare(a, b):
    ok = True
    with np.load(a, allow_pickle=False) as fa, np.load(b, allow_pickle=False) as fb:
        names_a, names_b = set(fa.files) - {META}, set(fb.files) - {META}
        if names_a != names_b:
            print("array sets differ: only in A %s, only in B %s" % (sorted(names_a - names_b), sorted(names_b - names_a)))
            ok = False
        for name in sorted(names_a & names_b):
            x, y = fa[name], fb[name]
            if x.shape != y.shape or x.dtype != y.dtype:
                print("%-28s shape/dtype differ: %s %s vs %s %s" % (name, x.shape, x.dtype, y.shape, y.dtype))
                ok = False
            elif np.array_equal(x, y):
                print("%-28s identical" % name)
            else:
                ok = False
                if np.issubdtype(x.dtype, np.number):
                    print("%-28s DIFFERENT, max |A-B| = %.6g" % (name, float(np.max(np.abs(x.astype(np.complex128) - y.astype(np.complex128))))))
                else:
                    print("%-28s DIFFERENT (%d of %d elements)" % (name, int(np.sum(x != y)), x.size))
    print("RESULT:", "all arrays identical" if ok else "arrays differ")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("digest")
    d.add_argument("paths", nargs="+", type=Path)
    p = sub.add_parser("portable")
    p.add_argument("src", type=Path)
    p.add_argument("dst", type=Path)
    p.add_argument("--map", action="append", default=[], metavar="WS_SUBPATH=REPLACEMENT")
    p.add_argument("--note", default=None, help="text stored as metadata['portable_asset']")
    c = sub.add_parser("compare")
    c.add_argument("a", type=Path)
    c.add_argument("b", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "digest":
        for path in a.paths:
            print(json.dumps({"file": str(path), "file_sha256": file_sha256(path), "array_digest": array_digest(path)}))
        return 0
    if a.cmd == "portable":
        maps = [tuple(m.split("=", 1)) for m in a.map]
        n = portable(a.src, a.dst, maps, a.note)
        print(json.dumps({"file": str(a.dst), "metadata_substitutions": n, "file_sha256": file_sha256(a.dst),
                          "array_digest": array_digest(a.dst)}))
        return 0
    return compare(a.a, a.b)


if __name__ == "__main__":
    raise SystemExit(main())
