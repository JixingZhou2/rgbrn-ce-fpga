"""CF2 identity and exact source closure. No preserved baseline is accepted."""
from pathlib import Path
from cf2_shared_config import (ARCHITECTURE,SPATIAL_LANES,DEFAULT_ENGINE_PE,ENGINE_OWNERS,
    CORE_RTL_FILES,require_engine_binding)
CORE_RTL_NAMES=frozenset(CORE_RTL_FILES)
RECEIVER_RTL_NAMES=frozenset(['bits_to_bytes.v', 'calc_mean.v', 'ce_bnn_layers.v', 'ce_bnn_pe.v', 'ce_bnn_prepost.v', 'ce_core_bhv.sv', 'ce_core_cf_adapter.sv', 'ce_core_dpi.sv', 'ce_core_rtl.v', 'ce_core_rtl_defs.vh', 'ce_core_trace.vh', 'ce_core_xcheck.svh', 'ce_snr_pc.v', 'chan_est.v', 'common_defs.v', 'common_params.v', 'complex_mult.v', 'complex_to_mag.v', 'complex_to_mag_sq.v', 'cosim_defs.v', 'crc32.v', 'deinterleave.v', 'delayT.v', 'demodulate.v', 'descramble.v', 'divider.v', 'dot11.v', 'dot11_setting_agent.v', 'dot11_side_ch_tb.v', 'dot11_tb.v', 'dpram.v', 'equalizer.v', 'fifo_sample_delay.v', 'ht_sig_crc.v', 'intf_64bit.v', 'mv_avg.v', 'mv_avg_dual_ch.v', 'ofdm_decoder.v', 'openofdm_rx.v', 'openofdm_rx_git_rev.v', 'openofdm_rx_pre_def.v', 'openofdm_rx_s_axi.v', 'phase.v', 'phy_len_calculation.v', 'power_trigger.v', 'rand_gen.v', 'rand_gen_tb.v', 'rate_to_idx.v', 'rot_after_fft.v', 'rotate.v', 'running_sum.v', 'running_sum_dual_ch.v', 'signal_watchdog.v', 'stage_mult.v', 'sync_long.v', 'sync_short.v', 'viterbi.v'])

def require_architecture(record,label="record"):
    try:require_engine_binding(record,DEFAULT_ENGINE_PE)
    except RuntimeError as exc:raise ValueError(label+": "+str(exc)) from exc
    return record

def require_tree(cf):
    cf=Path(cf).resolve()
    if cf.name!="channel_first" or cf.parent.name!="openwifi-hw-cf2r2":
        raise ValueError("Expected the independent openwifi-hw-cf2r2/channel_first tree")
    return cf

def require_core_paths(paths,cf):
    cf=require_tree(cf)
    actual=[Path(p).resolve() for p in paths]
    expected={cf/"rtl"/name for name in CORE_RTL_NAMES}
    if len(actual)!=14 or set(actual)!=expected:
        raise ValueError("CF2 requires the exact 14-file core RTL closure including cf_map_spatial.sv")
    return actual
