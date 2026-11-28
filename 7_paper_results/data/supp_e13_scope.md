| stage | LUT metric | LUT | LUT primitives | FF metric | FF | DSP48E2 | RAMB18 | RAMB36 | WNS/WHS (ns) | source |
|---|---|---|---|---|---|---|---|---|---|---|
| OOC core synthesis (V3 TGn-B weights) | CLB LUTs | 185093 | 235767 | FF primitives | 176072 | 1622 | 1080 | 0 | setup +1.417 / hold -0.047 | results/tgn_generalization_20261123/eval/hw_synth/comparison.json |
| OOC core synthesis (mixed A-F weights) | CLB LUTs | 184912 | 235657 | FF primitives | 176195 | 1639 | 1080 | 0 | n/a | results/tgn_generalization_20261123/eval/hw_synth/comparison.json |
| System routed: r1: accepted paper build (legacy weights, PS) | CLB LUTs | 201688 | - | CLB Registers | 203101 | 1940 | 1087 | 12 | +0.015 / +0.010 | docs/paper/board_20261121/data/fpga_implementation.csv |
| System routed: g3: V3 weights, PS build | CLB LUTs | 208402 | - | CLB Registers | 210068 | 1731 | 1087 | 12 | +0.029 / +0.006 | docs/paper/board_20261121/data/fpga_implementation.csv |
| System routed: jtf3: V3 weights, PS-free board platform | CLB LUTs | 217928 | - | CLB Registers | 218881 | 1731 | 1087 | 146 | +0.096 / +0.010 | docs/paper/board_20261121/data/fpga_implementation.csv |
