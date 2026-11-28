# Measured board power (PS System Controller over JTAG)

- measured_pl_unprogrammed_w: 1.6198535078356369
- measured_pl_programmed_idle_w: 3.0429417000000005
- measured_pl_load_w: 2.7677212736693964
- measured_pl_post_idle_w: 2.7060216509433963
- measured_ps_idle_w: 1.43988687
- measured_ps_load_w: 1.4422936732343912
- measured_total_rails_idle_w: 4.482828570000001
- measured_total_rails_load_w: 4.2100149469037875
- vectorless_jtf3_w: 4.894
- campaign_batches: 160
- campaign_status: PASS
- bitstream_sha256: b355228fce9f7c441d0b2adfa0916a6a5a4a85b7004b35d5e5bbfcc042aea8c1
- method: PS System Controller bare-metal app in OCM (MMU off) read PS I2C0 -> PCA9544 U60 mux -> INA226 (PL rails: VCCINT 2 mOhm, VCCBRAM/VCCAUX/VCC1V2/VCC3V3 5 mOhm; PS rails: VCCPSINTFP/LP/AUX 5 mOhm) at ~12 Hz; DDR log read over JTAG DAP physical address space
- note: the programmed-idle state draws slightly more PL power than the packet campaign (2.72 W vs 3.04 W); the design's free-running idle state is the higher-power state, so the measured PL design power is 2.72-3.04 W
- measured_at: 2026-11-25T16:00:49-05:00
