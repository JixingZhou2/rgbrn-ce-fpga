# -*- coding: utf-8 -*-
"""
rtlfe_batch.py -- openofdm_rx (openwifi) 接收前端的采样级 / 位精确 Python 模型, 批量向量化版
===========================================================================================
建模链路 (与 RTL 逐级核对过, 见 fe_validate.py):
  sync_short : |s|^2>>1 -> 16 点滑动平均>>4 ; s[n]conj(s[n-16])>>1 -> 16 点滑动平均>>4 -> |.| 近似 (max+min>>2)
               门限 = avg>>2 + avg>>3 (BETTER_SENSITIVITY) ; 平台计数 > min_plateau(100) 且正负 I 各 > 25 -> 检出
  sync_long  : 检出后跳过 32+22 个样点, 用 32 点 LTS 模板 (常数 Y, 复乘输出截 1 bit) 做互相关, 63 个候选取首个最大
               addr1 = i_peak + 1 - fft_win_shift ; FFT 窗起点 = b[addr1 + 22 - 32], b[k] = s[nr + 32 + k]
               CFO: s[n]conj(s[n-64])>>1 的 32 点滑动平均>>5 -> phase.v (atan LUT, 1/512 rad) -> ltf = round(-phase/64)
               每个样点旋转 e^{j m*ltf} (rotate.v: LUT 2048 刻度, 复乘截 1 bit, 再取 [26:11]) -> {re[15],re[13:0],0} 送 FFT
  FFT        : xfft v9 64 点无缩放, 输出取 [22:7] (等效 floor(FFT/128), 内部截断残差 ±2 LSB, 0.5% 的点)
  rot_after_fft : 信道估计符号按 k_signed * round(2*pi*512*fws/64) (fws=4 -> 201) 旋转, 输出 (p>>12)<<1
所有整数运算用 int64; 复乘截断 = 全精度积算术右移 1 位 (Xilinx complex multiplier, 32 bit 输出, 无舍入).
"""
import numpy as np
import os

FWS = 4                       # dot11_tb: fft_win_shift = 4
SXY = 201                     # rot_after_fft: 12864 >> 6 (fws=4)
NUM_STS_TAIL, NUM_ADD_SP_TO_SKIP = 32, 22
PI, PI_2, PI_4, PI_3_4, DOUBLE_PI = 1608, 804, 402, 1206, 3216
MAX_V = 1 << (31 - 9)
MIN_PLATEAU = 100
_Y = [(156, 0), (-5, 120), (40, 111), (97, -83), (21, -28), (60, 88), (-115, 55), (-38, 106),
      (98, 26), (53, -4), (1, 115), (-137, 47), (24, 59), (59, 15), (-22, -161), (119, 4),
      (62, 62), (37, -98), (-57, -39), (-131, -65), (82, -92), (70, -14), (-60, -81), (-56, 22),
      (-35, 151), (-122, 17), (-127, 21), (75, 74), (-3, -54), (-92, -115), (92, -106), (12, -98)]
YR = np.array([a for a, c in _Y], dtype=np.int64)
YI = np.array([c for a, c in _Y], dtype=np.int64)
_D = os.path.dirname(os.path.abspath(__file__))
ATAN = np.load(os.path.join(_D, 'atan_lut.npy')).astype(np.int64)          # 512 项, round(atan(i/512)*512)
ROT_COS = np.load(os.path.join(_D, 'rot_lut_cos.npy')).astype(np.int64)    # 512 项, ~cos(i/512)*2048
ROT_SIN = np.load(os.path.join(_D, 'rot_lut_sin.npy')).astype(np.int64)
LTS_K = np.array([0, 1, -1, -1, 1, 1, -1, 1, -1, 1, -1, -1, -1, -1, -1, 1, 1, -1, -1, 1, -1, 1, -1, 1, 1, 1, 1,
                  0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                  1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1, 1, 1, -1, -1, 1, 1, -1, 1, -1, 1, 1, 1, 1], dtype=np.int64)
MASK52 = LTS_K != 0
T_RTL = 256 * LTS_K            # 平坦信道、无噪、名义定时下 RTL 观测 y 的精确值 (见 fe_validate)


def cmult_trunc(ar, ai, br, bi):
    """Xilinx 复乘 16x16 -> 32 bit: 全精度积 >> 1 (向下取整)"""
    return (ar * br - ai * bi) >> 1, (ar * bi + ai * br) >> 1


def mag_approx(r, i):
    a = np.abs(r); b = np.abs(i)
    return np.maximum(a, b) + (np.minimum(a, b) >> 2)


def to16(v):
    return ((v + 32768) & 0xffff) - 32768


def run_sum(a, L, axis=-1):
    """沿 axis 的 L 点滑动和 (前 L-1 点为部分和, 与 RTL 的 mv_avg 一致)"""
    c = np.cumsum(a, axis=axis, dtype=np.int64)
    out = c.copy()
    sl = [slice(None)] * a.ndim; sl[axis] = slice(L, None)
    sl2 = [slice(None)] * a.ndim; sl2[axis] = slice(0, -L)
    out[tuple(sl)] = c[tuple(sl)] - c[tuple(sl2)]
    return out


# ----------------------------------------------------------------------------
def sync_short_batch(xr, xi, j_start=0, j_stop=None, thr_lag=2, sign_lag=1, first_prod=17, min_plateau=MIN_PLATEAU):
    """xr, xi: (B, L) int64. 返回每包检出的 iq_count (= j+3, j 为触发平台判定的样点), 未检出为 -1.
       流以 j_start 为起点复位 (prod 从 j_start+first_prod 起有效)."""
    B, L = xr.shape
    if j_stop is None: j_stop = L - 3
    msq = (xr * xr + xi * xi) >> 1
    msa = run_sum(msq, 16) >> 4
    pr, pi = cmult_trunc(xr[:, 16:], xi[:, 16:], xr[:, :-16], -xi[:, :-16])   # 样点 j 的积放在列 j-16
    prod_r = np.zeros_like(xr); prod_i = np.zeros_like(xi)
    prod_r[:, 16:] = pr; prod_i[:, 16:] = pi
    jp = j_start + first_prod
    prod_r[:, :jp] = 0; prod_i[:, :jp] = 0
    pav_r = run_sum(prod_r, 16) >> 4; pav_i = run_sum(prod_i, 16) >> 4
    dpm = mag_approx(pav_r, pav_i)
    plateau = np.zeros(B, np.int64); pos = np.zeros(B, np.int64); neg = np.zeros(B, np.int64)
    det = np.full(B, -1, np.int64)
    mp4 = min_plateau >> 2
    for j in range(jp, j_stop):
        iq = j + 3
        jt = iq - 1 - thr_lag
        ma = msa[:, jt]
        thr = (ma >> 2) + (ma >> 3)
        above = dpm[:, j] > thr
        hp = pos > mp4; hn = neg > mp4
        sgn_neg = xr[:, iq - sign_lag] < 0
        fire = above & (plateau > min_plateau)
        newdet = fire & hp & hn & (det < 0)
        det[newdet] = iq
        inc = above & ~fire
        plateau = np.where(inc, plateau + 1, 0)
        pos = np.where(inc & ~sgn_neg, pos + 1, np.where(above & ~fire, pos, 0))
        neg = np.where(inc & sgn_neg, neg + 1, np.where(above & ~fire, neg, 0))
        # fire -> 计数清零 (plateau/pos/neg 已由 np.where 处理: inc=False & above=True -> 0? 需显式)
        plateau[fire] = 0; pos[fire] = 0; neg[fire] = 0
    return det


def sync_long_timing_batch(xr, xi, nr, fws=FWS):
    """nr: (B,) 复位后第一个样点下标. 返回 addr1, win0(FFT 窗起点样点下标), i_peak, metrics(B,63)"""
    B = len(nr)
    base = nr + NUM_STS_TAIL + NUM_ADD_SP_TO_SKIP
    t = np.arange(-31, 63)
    idx = base[:, None] + t[None, :]                      # (B, 94)
    S_r = np.take_along_axis(xr, np.clip(idx, 0, xr.shape[1] - 1), 1)
    S_i = np.take_along_axis(xi, np.clip(idx, 0, xi.shape[1] - 1), 1)
    S_r[:, :31] = 0; S_i[:, :31] = 0                       # 复位后缓冲为 0
    met_r = np.zeros((B, 63), np.int64); met_i = np.zeros((B, 63), np.int64)
    for m in range(32):
        pr, pi = cmult_trunc(S_r[:, m:m + 63], S_i[:, m:m + 63], YR[m], YI[m])
        met_r += pr; met_i += pi
    met = mag_approx(met_r, met_i)
    ib = np.argmax(met, axis=1)                            # 首个最大 (RTL: metric > metric_max1 严格大于)
    addr1 = ib + 1 - fws
    win0 = nr + NUM_STS_TAIL + (addr1 + NUM_ADD_SP_TO_SKIP - 32)
    return addr1, win0, ib, met


def phase_rtl_batch(i, q):
    """phase.v 向量化: 输入 int64 (已是 32 bit 范围), 输出 1/512 rad 单位"""
    ai = np.abs(i); aq = np.abs(q)
    swap = ai < aq
    mx = np.where(swap, aq, ai); mn = np.where(swap, ai, aq)
    big = mx > MAX_V
    dividend = np.where(big, mn, (mn << 9) & 0xffffffff)
    divisor = np.where(big, mx >> 9, mx)
    quot = np.where(divisor > 0, dividend // np.maximum(divisor, 1), 0)
    addr = np.minimum(quot, 511)
    p = ATAN[addr]
    code = (i < 0).astype(np.int64) * 4 + (q < 0).astype(np.int64) * 2 + swap.astype(np.int64)
    tab = np.stack([p, PI_2 - p, -p, p - PI_2, PI - p, PI_2 + p, p - PI, -PI_2 - p], 1)
    return np.take_along_axis(tab, code[:, None], 1)[:, 0]


def ltf_from_phase_batch(ph):
    """sync_long: ltf_phase_offset_int = round(-phase_out/64) (RTL 舍入规则)"""
    p = ph.astype(np.int64)
    pneg = (-p) & 0xffff
    bit5 = (pneg >> 5) & 1
    v1 = np.where(pneg < 32768, pneg, pneg - 65536) >> 6
    v2 = -(p >> 6)
    return np.where(bit5 == 0, v1, v2)


def cfo_batch(xr, xi, n_end):
    """s[n]conj(s[n-64])>>1 在 n_end-31..n_end 的 32 点和 >>5, 再求相位. 返回 (avg_r, avg_i, phase)"""
    t = np.arange(-31, 1)
    idx = n_end[:, None] + t[None, :]
    a_r = np.take_along_axis(xr, idx, 1); a_i = np.take_along_axis(xi, idx, 1)
    b_r = np.take_along_axis(xr, idx - 64, 1); b_i = np.take_along_axis(xi, idx - 64, 1)
    pr, pi = cmult_trunc(a_r, a_i, b_r, -b_i)
    sr = pr.sum(1) >> 5; si = pi.sum(1) >> 5
    return sr, si, phase_rtl_batch(sr, si)


def rot_lut_batch(phase):
    """rotate.v: phase (int64 数组, 1/512 rad, |phase|<=PI) -> (rot_i, rot_q) 2048 刻度"""
    pa = np.abs(phase); neg = phase < 0
    q0 = pa <= PI_4; q1 = (pa > PI_4) & (pa <= PI_2); q2 = (pa > PI_2) & (pa <= PI_3_4); q3 = pa > PI_3_4
    ap = np.where(q0, pa, np.where(q1, PI_2 - pa, np.where(q2, pa - PI_2, PI - pa))) & 511
    c = ROT_COS[ap]; s = ROT_SIN[ap]
    ri = np.where(q0, c, np.where(q1, s, np.where(q2, -s, -c)))
    rq = np.where(q0, s, np.where(q1, c, np.where(q2, c, s)))
    rq = np.where(neg, -rq, rq)
    return ri, rq


def rotate_batch(ii, qq, phase):
    """rotate.v 输出 (p[26:11]): (full>>1)>>11, 16 bit"""
    ri, rq = rot_lut_batch(phase)
    pi_, pq_ = cmult_trunc(ii, qq, ri, rq)
    return to16(pi_ >> 11), to16(pq_ >> 11)


def fft_in_bitshift(v):
    """sync_long: {v[15], v[13:0], 1'b0}"""
    v16 = v & 0xffff
    out = ((v16 & 0x3fff) << 1) | (v16 & 0x8000)
    return to16(out)


PHASE_M0 = 0     # 探针校准 (fe_cfo30): 首个 FFT 样点 phase_correction = 0, 之后每样点 += ltf


def wrap_pi_seq(ltf, M):
    """逐样点复现 sync_long 的 phase_correction / next_phase_correction 序列 (无 GI 跳变, 仅 LTS1/LTS2 128 点)"""
    B = len(ltf)
    pc = np.zeros((B, M), np.int64)
    nxt = ltf.copy()             # long_preamble_detected: phase_correction<=0, next<=ltf
    cur = np.zeros(B, np.int64)
    pos = ltf > 0
    for m in range(M):
        pc[:, m] = cur
        # raw_stb: phase_correction <= next (回绕), next <= next (回绕) + ltf
        over = pos & (nxt > PI); under = (~pos) & (nxt < -PI)
        cur = np.where(over, nxt - DOUBLE_PI, np.where(under, nxt + DOUBLE_PI, nxt))
        nxt = cur + ltf
    return pc


def fft_rtl_batch(fin_r, fin_i):
    """xfft 无缩放 + 输出 [22:7]: floor(FFT/128). fin: (B,64) int64 -> (B,64) int64 (re, im)"""
    X = np.fft.fft(fin_r + 1j * fin_i, axis=1)
    return np.floor(X.real / 128).astype(np.int64), np.floor(X.imag / 128).astype(np.int64)


def rot_after_fft_phase_seq(sxy):
    """rot_after_fft.v 的 next_sym_phase 逐 bin 序列 (sc_count==31 处翻转, 每步在 ±PI 回绕), 返回 (64,) bin k 的 sym_phase"""
    ph = np.zeros(64, np.int64); nxt = 0
    for sc in range(64):
        ph[sc] = nxt
        if sc == 31:
            v = -nxt - sxy
        else:
            v = nxt + sxy
        if v < -PI: v += DOUBLE_PI
        elif v > PI: v -= DOUBLE_PI
        nxt = v
    return ph


def rot_after_fft_ce_batch(yr, yi):
    """信道估计符号: 第 k 个 bin 旋转 k_signed*SXY (rot_after_fft 的 next_sym_phase 序列), 输出 (p>>12)<<1"""
    k = np.arange(64); ks = np.where(k >= 32, k - 64, k)
    ph = rot_after_fft_phase_seq(SXY)
    B = yr.shape[0]
    phb = np.broadcast_to(ph, (B, 64))
    oi, oq = rotate_batch(yr, yi, phb)
    return to16(oi << 1), to16(oq << 1)


def front_end_batch(xr, xi, j_start=0, j_stop=None, cfo_latch_offset=None):
    """整条链: (B,L) int64 样点 -> dict(det, nr, addr1, win0, ltf, phase_out, y1, y2, ok)
       cfo_latch_offset: 相位锁存所用 prod_avg 的末样点相对 T1... 由探针校准 (见 CFO_END_OFF)."""
    B, L = xr.shape
    det = sync_short_batch(xr, xi, j_start, j_stop)
    ok = det >= 0
    nr = np.where(ok, det, 0)
    addr1, win0, ib, met = sync_long_timing_batch(xr, xi, nr)
    # CFO 锁存: 锁存时刻 iq=L 的前一拍 phase_out, 对应 prod_avg 末样点 idx = L - 11 = nr + ib + CFO_END_OFF
    n_end = nr + ib + CFO_END_OFF
    n_end = np.clip(n_end, 95, L - 1)
    sr, si, ph = cfo_batch(xr, xi, n_end)
    ltf = ltf_from_phase_batch(ph)
    # 128 个样点: LTS1 窗 + LTS2 窗 (连续)
    m = np.arange(128)
    idx = np.clip(win0[:, None] + m[None, :], 0, L - 1)
    raw_r = np.take_along_axis(xr, idx, 1); raw_i = np.take_along_axis(xi, idx, 1)
    pc = wrap_pi_seq(ltf, 128 + PHASE_M0)[:, PHASE_M0:PHASE_M0 + 128]
    ri, rq = rotate_batch(raw_r, raw_i, pc)
    fr = fft_in_bitshift(ri); fi = fft_in_bitshift(rq)
    y = []
    for s in range(2):
        Yr, Yi = fft_rtl_batch(fr[:, 64 * s:64 * s + 64], fi[:, 64 * s:64 * s + 64])
        y.append(rot_after_fft_ce_batch(Yr, Yi))
    return dict(det=det, nr=nr, addr1=addr1, win0=win0, ib=ib, ltf=ltf, phase_out=ph, pavg=(sr, si),
                y1=y[0], y2=y[1], ok=ok, fft_in=(fr, fi), pc=pc)


CFO_END_OFF = 100       # 探针校准 (fe_cfo12/30, flat20 各 20/20 位精确): 锁存用的是上一拍 phase_out (phase_out_neg 寄存器晚一拍),
                        # 其 prod_avg 末样点 = nr + ib + 100 (锁存时刻 iq 的 phase_out 对应 +101)
