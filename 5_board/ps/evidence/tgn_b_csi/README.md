# TGn-B CSI read-back

The six PS/ZCU102 cases use ten packets each. Every case produces 1,280 CSI records, for 7,680 words total. The packed payload and sample index match the RTL `new_lts.txt` in all six cases. Each 2,701-record board stream also matches its complete RTL event stream byte for byte. The closing five-case sanity replay passed.

`board_records/` holds the 64-bit DDR read-back in binary and hexadecimal. `rtl_reference/<case>/` holds the matching RTL CSI fields and full record stream. `board_per_batches.csv` contains the board counters, `ce_all_cases_summary.json` contains word and stream comparisons, and `sanity_close/` contains the closing checks. Run `python -B 5_board/ps/verify_evidence.py` from the repository root to reproduce the comparisons from the raw records.
