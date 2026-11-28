"""Shared helpers of the fixed-point accuracy experiment (portable: no workstation paths).

Locations (the first one that is set wins):
  repository root   $RGBRN_ROOT, else found through tools/repo_root.py
  test dataset      --data, $RGBRN_FIXEDPOINT_DATA, else <root>/work/data/test/dataset.npz
                    (release asset ``data_tgnb_v3``: ``python -B tools/fetch_assets.py --extract --only data_tgnb_v3``)
  checkpoint        $RGBRN_FIXEDPOINT_CKPT, else <root>/2_training/checkpoints/paper_model/model.pt
  MEM parameters    --params, $RGBRN_FIXEDPOINT_PARAMS, else the six V3 MEM files of the RTL verification,
                    <root>/hardware/openwifi-hw-cf2r2/channel_first/model/params_v3
  C++ weights       <root>/3_simulation/cpp/receiver_checkpoint_weights.h (bound to the checkpoint above)
  outputs           --out, default <root>/work/fixedpoint  (never the tracked folder of the recorded results)
"""
import sys
sys.dont_write_bytecode = True
import hashlib
import os
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
_TOOLS = next(p for p in HERE.parents if (p / "tools" / "repo_root.py").is_file()) / "tools"
sys.path.insert(0, str(_TOOLS))
import repo_root as rr  # noqa: E402

ROOT = rr.repo_root()
RECORDED = HERE                                   # tracked results of the paper run live next to the scripts
SIM = ROOT / "3_simulation"
CF_SCRIPTS = SIM / "rtl_cosim" / "openwifi-hw-cf2r2" / "channel_first" / "scripts"
for _p in (str(SIM), str(CF_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)


def _env_path(name, default):
    value = os.environ.get(name)
    return Path(value) if value else Path(default)


DEFAULT_DATA = _env_path("RGBRN_FIXEDPOINT_DATA", ROOT / "work" / "data" / "test" / "dataset.npz")
DEFAULT_CKPT = _env_path("RGBRN_FIXEDPOINT_CKPT", ROOT / "2_training" / "checkpoints" / "paper_model" / "model.pt")
DEFAULT_PARAMS = _env_path("RGBRN_FIXEDPOINT_PARAMS", ROOT / "hardware" / "openwifi-hw-cf2r2" / "channel_first" / "model" / "params_v3")
DEFAULT_WEIGHTS = SIM / "cpp" / "receiver_checkpoint_weights.h"
DEFAULT_OUT = ROOT / "work" / "fixedpoint"
PUBLISHED_CSV = ROOT / "7_paper_results" / "data" / "nmse_by_snr.csv"
PUBLISHED_METHOD = "tgnb_adapted"                 # the RG-BRN row of the headline table


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def rel(path):
    """Repository-relative POSIX string of a path (absolute path kept only when outside the repository)."""
    p = Path(path).resolve()
    try:
        return p.relative_to(ROOT).as_posix()
    except ValueError:
        return p.name


def check_out(out):
    """Refuse the tracked folder of the recorded results as an output directory."""
    out = Path(out).resolve()
    if out == RECORDED or RECORDED in out.parents:
        raise SystemExit("refusing to write into the tracked results folder; use --out (default work/fixedpoint)")
    out.mkdir(parents=True, exist_ok=True)
    return out


def load_test(path=None):
    if not Path(path or DEFAULT_DATA).is_file():
        raise SystemExit(f"test dataset not found: {path or DEFAULT_DATA}\n"
                         "extract the release asset: python -B tools/fetch_assets.py --extract --only data_tgnb_v3 "
                         "(or pass --data / set RGBRN_FIXEDPOINT_DATA)")
    from paper_experiments.data import load_dataset
    return load_dataset(path or DEFAULT_DATA)


def raw_int16(d):
    """(N,64,4) int16 = [y1_i, y1_q, y2_i, y2_q] with LTS sign applied (RTL input, scale 1)."""
    from paper_experiments.data import LTS_SIGN
    y1 = d["h1"] * LTS_SIGN
    y2 = d["h2"] * LTS_SIGN
    arr = np.stack([y1.real, y1.imag, y2.real, y2.imag], axis=2)
    assert np.all(arr == np.rint(arr)) and np.abs(arr).max() < 32768
    return arr.astype(np.int16)


def nmse_ratio(pred, d):
    """per-sample NMSE vs href on the 52 active tones (same function as the headline evaluation)."""
    from paper_experiments.metrics import nmse_per_sample
    return nmse_per_sample(pred, d["href"], d["mask"])


def run_integer_rows(raw, rows, params, progress=100):
    """Run the independent integer model (check_integer_model.infer) on ``rows`` of ``raw``.

    Returns (h (n,64) complex128 in units of y, dict of integer scalars noise / snr_q4 / g_q15 / rms_q, seconds).
    """
    import time
    import check_integer_model as m
    n = len(rows)
    h = np.zeros((n, 64), np.complex128)
    sc = {k: np.zeros(n, np.int64) for k in ("noise", "snr_q4", "g_q15", "rms_q")}
    t0 = time.perf_counter()
    for i, r in enumerate(rows):
        res = m.infer(raw[r].tolist(), params)
        hh = np.array(res["h"], dtype=np.int64)          # (64,2)
        h[i] = hh[:, 0] + 1j * hh[:, 1]
        for k in sc:
            sc[k][i] = res[k]
        if progress and (i + 1) % progress == 0:
            print(f"{i + 1}/{n} {time.perf_counter() - t0:.1f}s", flush=True)
    return h, sc, time.perf_counter() - t0


def load_params(directory=None):
    import check_integer_model as m
    return m.parameters(Path(directory or DEFAULT_PARAMS))
