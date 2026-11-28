"""Export all fixed-point RG-BRN parameter memories from a floating checkpoint header.

The RTL geometry stays fixed. This exports quantized weights, not new accuracy claims.
An existing output directory is rejected; production source trees are never modified.
"""
from pathlib import Path
import argparse
import hashlib
import json
import math
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
HELPERS = Path(__file__).resolve().parent / "rtl_export"
sys.path.insert(0, str(HELPERS))
from hdrparse import parse_header
from mem2hdr import FILES, read_mem

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def require(ok, message):
    if not ok:
        raise ValueError(message)

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--header", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    header = args.header.resolve()
    out = args.out.resolve()
    require(header.is_file(), "floating header does not exist")
    require(not out.exists(), "output already exists; use a new directory")
    values = parse_header(header)
    expected = dict(CE_NBLOCK=7, CE_CH=64, CE_NFFT=64, CE_GROUPS=8,
                    CE_CPG=8, CE_K=3, CE_KIO=5, CE_NOISE_MODE=2)
    for key, value in expected.items():
        require(values.get(key) == value, "incompatible RTL geometry/mode: " + key)
    for key, expected_list in [("CE_DILS_C1", [1,2,3,4,6,8,11,16]),
                               ("CE_DILS_C2", [2,3,4,6,8,10,14,16])]:
        require(values[key].tolist() == expected_list, "incompatible dilation layout")
    mask = [int((0b1111111111111111111111111100000000000111111111111111111111111110 >> k) & 1) for k in range(64)]
    lts_neg = 0b0000101001100000010100110000000000000000010101100111110101001100
    require(values["CE_TONE_MASK"].tolist() == mask, "incompatible tone mask")
    require(all(not mask[k] or values["CE_LTS_SIGN"][k] == (-1 if (lts_neg >> k)&1 else 1) for k in range(64)), "incompatible L-LTF sign map")
    for key, shape in [("CE_STEM_W", (64,4,5)), ("CE_HEAD_W", (2,66,5))]:
        require(values[key].shape == shape, "incompatible tensor layout: " + key)
    out.mkdir(parents=True)
    for name in ["export_rtl_params.py", "export_snr_params.py"]:
        subprocess.run([sys.executable, str(HELPERS/name), str(header), str(out),
                        "--tag", "RG-BRN_TGnB"], check=True)
    data = json.loads((out/"bnn_params.json").read_text())
    require(not data["saturated"], "parameter saturation detected; review export before deployment")
    subprocess.run([sys.executable, str(HELPERS/"mem2hdr.py"), str(out),
                    str(out/"ce_core_params_fx.h")], check=True)
    evidence = {}
    for _, name, depth, width, _ in FILES:
        words = read_mem(out/name, depth, width)
        # Canonical parameter identity ignores timestamps and descriptive comments.
        canonical = "".join(f"{w:0{(width+3)//4}x}\n" for w in words).encode("ascii")
        evidence[name] = dict(words=depth, width_bits=width, file_sha256=sha(out/name),
                             parameter_words_sha256=hashlib.sha256(canonical).hexdigest())
    text = header.read_text()
    match = re.search(r"checkpoint_sha256:\s*([0-9a-f]{64})", text)
    info = dict(header_sha256=sha(header), checkpoint_sha256=match.group(1) if match else None,
                architecture=expected, mu=values["CE_MU"], s_raw=values["CE_S_RAW"],
                gate_s=data["gate"]["gate_s"], parameter_saturation_count=0,
                quantization="Existing RTL formats; round-half-even parameter export; fixed-point execution differs from floating inference",
                memories=evidence, fixed_cpp_header_sha256=sha(out/"ce_core_params_fx.h"),
                scope="Parameter export only; validate RTL vs the same-MEM fixed-point reference before claiming implementation correctness")
    (out/"export_manifest.json").write_text(json.dumps(info, indent=2)+"\n", encoding="utf-8")
    print("Wrote six memories, fixed C++ header, and export_manifest.json")

if __name__ == "__main__":
    main()
