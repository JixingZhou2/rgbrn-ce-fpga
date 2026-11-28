"""Parameter MEM layout used by the board source-binding check.

`PARAMETER_LAYOUT` and the strict `read_mem` parser are extracted verbatim from
the original workspace's ``scripts/rtl_checkpoint_export.py`` (only these two
definitions are needed here).  Keeping them local avoids importing the training
export helper, which drags in PyTorch and model-training modules that are not
part of this hardware package.
"""
from pathlib import Path


PARAMETER_LAYOUT = (
    ("bnn_weights.mem", 2688, 64), ("bnn_rsign.mem", 896, 16),
    ("bnn_rprelu.mem", 896, 48), ("bnn_affine.mem", 960, 36),
    ("bnn_fp_layers.mem", 2008, 16), ("bnn_snr.mem", 128, 60),
)


def read_mem(path: Path, depth: int, width: int):
    """Strict readmemh parser: require every address exactly once, within width."""
    words = [None] * depth
    address = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        for token in line.split("//", 1)[0].split():
            if token.startswith("@"):
                address = int(token[1:], 16)
                continue
            value = int(token, 16)
            if not 0 <= address < depth or words[address] is not None or not 0 <= value < (1 << width):
                raise ValueError(f"invalid or duplicate MEM word/address in {path.name} at {address}: {token}")
            words[address] = value
            address += 1
    if any(word is None for word in words):
        raise ValueError(f"incomplete MEM file {path.name}: expected {depth} initialized words")
    return words
