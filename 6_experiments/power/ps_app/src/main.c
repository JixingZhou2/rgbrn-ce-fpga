/*
 * ZCU102 System Controller (PS) power logger.
 *
 * Runs as a bare-metal AArch64 application on the ZynqMP PS, loaded over JTAG.
 * It reads the board INA226 power monitors through PS I2C0:
 *   - TCA9544 mux U60 at 0x75: channel 0 = PS_PMBUS, channel 1 = PL_PMBUS
 *   - PL rails  (mux ch1): VCCINT 0x40 (2 mOhm), VCCBRAM 0x41, VCCAUX 0x42,
 *                          VCC1V2 0x43, VCC3V3 0x44 (all 5 mOhm)
 *   - PS rails  (mux ch0): VCCPSINTFP 0x40, VCCPSINTLP 0x41, VCCPSAUX 0x42
 *     (8 channels; those three are the PS rails needed for PS power)
 *
 * Every sample stores the INA226 bus-voltage and shunt-voltage registers of
 * all channels in a DDR ring buffer; the host reads the buffer over JTAG and
 * converts to currents/power using the shunt values above.
 */
#include "xiicps.h"
#include <stdint.h>

#define I2C0_BASE        0xFF020000U
#define I2C_REF_HZ       100000000U
#define I2C_SCL_HZ       100000U

#define MUX_ADDR         0x75U
#define MUX_CH0          0x04U   /* PCA9544: regval = chan | 0x04 */
#define MUX_CH1          0x05U

#define INA_REG_CONFIG   0x00U
#define INA_REG_SHUNT    0x01U
#define INA_REG_BUS      0x02U
#define INA_CONFIG_VAL   0x4527U /* avg 16, 1.1 ms bus+shunt, continuous */

#define LOG_BASE         0x01000000UL
#define LOG_MAX          120000UL
#define NR_PL            5U
#define NR_PS            3U
#define NR_RAILS         (NR_PL + NR_PS)

typedef struct {
    uint32_t magic;
    uint32_t version;
    uint32_t count;
    uint32_t errors;
    uint32_t nrails;
    uint32_t status;
} log_hdr_t;

typedef struct {
    uint32_t idx;
    uint16_t bus_mv[NR_RAILS];    /* INA226 bus voltage, 1.25 mV LSB */
    uint16_t shunt_uv[NR_RAILS];  /* INA226 shunt voltage, 2.5 uV LSB */
} log_sample_t;

static const uint8_t pl_addr[NR_PL]  = {0x40U, 0x41U, 0x42U, 0x43U, 0x44U};
static const uint8_t ps_addr[NR_PS]  = {0x40U, 0x41U, 0x42U};

static XIicPs iic;

static int32_t i2c_wait_idle(void)
{
    uint32_t t;
    for (t = 0U; t < 5000000U; t++) {
        if (XIicPs_BusIsBusy(&iic) == 0U) {
            return 0;
        }
    }
    return -1;
}

static int32_t i2c_write_bytes(uint16_t addr, const uint8_t *buf, int32_t n)
{
    int32_t st;
    (void)i2c_wait_idle();
    st = XIicPs_MasterSendPolled(&iic, (uint8_t *)buf, n, addr);
    (void)i2c_wait_idle();
    return st;
}

static int32_t i2c_write_reg16(uint16_t addr, uint8_t reg, uint16_t val)
{
    uint8_t b[3];
    b[0] = reg;
    b[1] = (uint8_t)(val >> 8);
    b[2] = (uint8_t)(val & 0xFFU);
    return i2c_write_bytes(addr, b, 3);
}

static int32_t i2c_read_reg16(uint16_t addr, uint8_t reg, uint16_t *out)
{
    uint8_t rb[2];
    int32_t s1, s2;
    (void)i2c_wait_idle();
    (void)XIicPs_SetOptions(&iic, XIICPS_REP_START_OPTION);
    s1 = XIicPs_MasterSendPolled(&iic, &reg, 1, addr);
    s2 = XIicPs_MasterRecvPolled(&iic, rb, 2, addr);
    (void)XIicPs_ClearOptions(&iic, XIICPS_REP_START_OPTION);
    (void)i2c_wait_idle();
    if ((s1 != (int32_t)XST_SUCCESS) || (s2 != (int32_t)XST_SUCCESS)) {
        return -1;
    }
    *out = (uint16_t)(((uint16_t)rb[0] << 8) | (uint16_t)rb[1]);
    return 0;
}

static int32_t mux_select(uint8_t val)
{
    return i2c_write_bytes(MUX_ADDR, &val, 1);
}

static void log_init(void)
{
    log_hdr_t *h = (log_hdr_t *)LOG_BASE;
    h->magic = 0x504F5752U; /* POWR */
    h->version = 1U;
    h->count = 0U;
    h->errors = 0U;
    h->nrails = NR_RAILS;
    h->status = 1U; /* app alive */
}

static void ina_config_all(void)
{
    uint32_t i;
    (void)mux_select(MUX_CH1);
    for (i = 0U; i < NR_PL; i++) {
        (void)i2c_write_reg16(pl_addr[i], INA_REG_CONFIG, INA_CONFIG_VAL);
    }
    (void)mux_select(MUX_CH0);
    for (i = 0U; i < NR_PS; i++) {
        (void)i2c_write_reg16(ps_addr[i], INA_REG_CONFIG, INA_CONFIG_VAL);
    }
}

int main(void)
{
    XIicPs_Config cfg;
    log_hdr_t *h = (log_hdr_t *)LOG_BASE;
    log_sample_t *s = (log_sample_t *)(LOG_BASE + 32U);
    uint32_t idx = 0U;
    uint32_t errs = 0U;
    uint32_t i;
    volatile uint32_t d;

    log_init();

    cfg.DeviceId = 0U;
    cfg.BaseAddress = I2C0_BASE;
    cfg.InputClockHz = I2C_REF_HZ;
    (void)XIicPs_CfgInitialize(&iic, &cfg, cfg.BaseAddress);
    (void)XIicPs_SetSClk(&iic, I2C_SCL_HZ);
    (void)XIicPs_SetOptions(&iic, XIICPS_7_BIT_ADDR_OPTION);

    ina_config_all();

    h->status = 2U; /* configured */

    while (idx < LOG_MAX) {
        uint16_t v;
        s[idx].idx = idx;
        (void)mux_select(MUX_CH1);
        for (i = 0U; i < NR_PL; i++) {
            if (i2c_read_reg16(pl_addr[i], INA_REG_BUS, &v) != 0) { v = 0xFFFFU; errs++; }
            s[idx].bus_mv[i] = v;
            if (i2c_read_reg16(pl_addr[i], INA_REG_SHUNT, &v) != 0) { v = 0xFFFFU; errs++; }
            s[idx].shunt_uv[i] = v;
        }
        (void)mux_select(MUX_CH0);
        for (i = 0U; i < NR_PS; i++) {
            if (i2c_read_reg16(ps_addr[i], INA_REG_BUS, &v) != 0) { v = 0xFFFFU; errs++; }
            s[idx].bus_mv[NR_PL + i] = v;
            if (i2c_read_reg16(ps_addr[i], INA_REG_SHUNT, &v) != 0) { v = 0xFFFFU; errs++; }
            s[idx].shunt_uv[NR_PL + i] = v;
        }
        idx++;
        h->count = idx;
        h->errors = errs;
        for (d = 0U; d < 200000U; d++) { __asm__ volatile("nop"); }
    }
    h->status = 3U; /* finished (buffer full) */
    for (;;) {
        for (d = 0U; d < 1000000U; d++) { __asm__ volatile("nop"); }
    }
}
