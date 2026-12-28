/* SPDX-License-Identifier: GPL-3.0-or-later (with the linking exception in LICENSE-EXCEPTION.md)
 * Changes: Copyright (C) 2026 nextguyover
 *
 * Derived from ESPIQ (firmware/chips/esp32: radio.c, tx.c, capture.c), Copyright (C) 2026 Andste82. */
#include "radio.h"

#include "esp_attr.h"
#include "esp_brownout.h"
#include "esp_phy_cert_test.h"
#include "esp_private/rtc_clk.h"
#include "esp_rom_sys.h"
#include "hal/wdt_hal.h"
#include "nvs_flash.h"
#include "soc/dport_access.h"
#include "soc/rtc.h"
#include "xtensa/xtruntime.h"

#define TX_SAMPLE_REG   0x3ff450d0u            /* I in bits 9:0, Q in 19:10 */
#define TX_FORCE_REG    0x600312e0u            /* bits 18:15 = 1: the vendor's "continuous transmit" */
#define FE_FORCE_REG    0x3ff460a0u
#define GAIN_REG        0x3ff5c02cu
#define GAIN_FORCE      (1u << 23)
#define DUMP_CTRL_REG   0x60033d90u
#define DUMP_LANES_REG  0x60033dc4u
#define DUMP_16M        (1u << 16)
#define DUMP_DONE       (1u << 18)
#define DUMP_TRIGGER    (1u << 19)
#define DUMP_RUN        (1u << 31)
#define OWNER_REG       0x3ff000a8u
#define ANA_PLL         0x62u
#define ANA_FILTER      0x67u
#define SAMPLE_CYCLES   30u
#define TONE_BACKOFF    80                     /* above 84 the vendor's sum can wrap to full power */

/* Private functions of the PHY library and the ROM. */
void set_chanfreq(unsigned mhz, unsigned mode);
void txcal_debuge_mode(int v);
void ram_txcal_work_mode(void);
void rom_set_rf_freq_offset(unsigned xtal, unsigned mhz, int offset);
void rom_pbus_workmode(void);
void rom_pbus_xpd_tx_off(void);
void rom_pbus_xpd_rx_on(int v);
void rom_set_rxclk_en(int v);
void rom_stop_tx_tone(int v);
unsigned ram_chip_i2c_readReg(unsigned block, unsigned host, unsigned reg);
void ram_chip_i2c_writeReg(unsigned block, unsigned host, unsigned reg, unsigned value);

int cmd_parse(void);                           /* librftest.a wants this symbol of its console */
int cmd_parse(void) { return -1; }

static bool started;
static volatile int trim;                      /* the other core may change it during a run */
static unsigned gain = 50;

static inline uint32_t rd(uint32_t a) { return *(volatile uint32_t *)a; }
static inline void wr(uint32_t a, uint32_t v) { *(volatile uint32_t *)a = v; }

/* ---------- watchdog ---------- */

void radio_watchdog(uint32_t ms)
{
    wdt_hal_context_t c = RWDT_HAL_CONTEXT_DEFAULT();
    wdt_hal_init(&c, WDT_RWDT, 0, false);
    const uint32_t ticks = (uint32_t)((uint64_t)ms * rtc_clk_slow_freq_get_hz() / 1000u);
    wdt_hal_write_protect_disable(&c);
    wdt_hal_config_stage(&c, WDT_STAGE0, ticks, WDT_STAGE_ACTION_RESET_RTC);
    wdt_hal_enable(&c);
    wdt_hal_feed(&c);
    wdt_hal_write_protect_enable(&c);
}

void radio_feed(void)
{
    wdt_hal_context_t c = RWDT_HAL_CONTEXT_DEFAULT();
    wdt_hal_write_protect_disable(&c);
    wdt_hal_feed(&c);
    wdt_hal_write_protect_enable(&c);
}

/* The test library's Bluetooth part writes two tables to the fixed addresses 0x3ffb0040 to 0x3ffb008f, the memory of the
 * Bluetooth controller. Without Bluetooth in the build the linker puts variables of the system there, among them the
 * locks of the flash driver and of the interrupt allocator. So put them back before anyone else can read them. The
 * tables are only for Bluetooth packets. See firmware/README.md, "Saving while the radio runs". */
#define BT_TABLES ((volatile uint32_t *)0x3ffb0040u)
#define BT_WORDS  20u

void __real_rf_rw_init(void *functions);
void __wrap_rf_rw_init(void *functions);

void IRAM_ATTR __wrap_rf_rw_init(void *functions)
{
    uint32_t kept[BT_WORDS];
    const int other = esp_cpu_get_core_id() ? 0 : 1;
    const unsigned level = XTOS_SET_INTLEVEL(XCHAL_EXCM_LEVEL);
    esp_cpu_stall(other);
    for (unsigned k = 0; k < BT_WORDS; k++) kept[k] = BT_TABLES[k];
    __real_rf_rw_init(functions);
    for (unsigned k = 0; k < BT_WORDS; k++) BT_TABLES[k] = kept[k];
    esp_cpu_unstall(other);
    XTOS_RESTORE_INTLEVEL(level);
}

/* ---------- start and tuning ---------- */

bool radio_started(void) { return started; }

bool radio_start(void)
{
    if (started) return true;
    esp_err_t e = nvs_flash_init();            /* the PHY keeps its calibration there */
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        e = nvs_flash_init();
    }
    if (e != ESP_OK || esp_brownout_register_callback(radio_reset) != ESP_OK) return false;
    esp_rom_install_channel_putc(1, NULL);     /* the library prints through the ROM */
    esp_rom_install_channel_putc(2, NULL);
    esp_wifi_power_domain_on();
    esp_phy_rftest_config(1);
    esp_phy_rftest_init();
    radio_watchdog(1000);                      /* the init has switched it off */
    DPORT_WRITE_PERI_REG(OWNER_REG, DPORT_READ_PERI_REG(OWNER_REG) & ~(3u << 5));
    esp_phy_test_start_stop(0);
    for (unsigned rail = 1; rail <= 2; rail++) /* receive filter: narrowest */
        ram_chip_i2c_writeReg(ANA_FILTER, 1, rail, 0x80u | 127u);
    radio_channel(2442);
    radio_rx_on();
    started = true;
    return true;
}

void radio_trim(int steps) { trim = steps; }

void radio_channel(int mhz)
{
    int n = (mhz - 2407 + 2) / 5;
    n = n < 1 ? 1 : n > 13 ? 13 : n;
    set_chanfreq((unsigned)(2407 + 5 * n), 0);
}

void IRAM_ATTR radio_tune(int mhz, int khz)
{
    const unsigned pll = ram_chip_i2c_readReg(ANA_PLL, 1, 0);
    ram_chip_i2c_writeReg(ANA_PLL, 1, 0, pll & ~0x80u);
    rom_set_rf_freq_offset(0, (unsigned)mhz, khz * 1024 / 1000 + trim);
}

/* ---------- transmit ---------- */

/* esp_phy_wifi_tx_tone() without its tone: it opens the chain with txcal_debuge_mode() and then starts the tone. */
void IRAM_ATTR radio_tx_on(uint32_t idle)
{
    wr(TX_SAMPLE_REG, idle);
    wr(TX_FORCE_REG, (rd(TX_FORCE_REG) & ~(15u << 15)) | 1u << 15);
    txcal_debuge_mode(0);
    wr(TX_SAMPLE_REG, idle);
}

void radio_tx_on_vendor(int mhz, uint32_t idle)
{
    int n = (mhz - 2407 + 2) / 5;
    n = n < 1 ? 1 : n > 13 ? 13 : n;
    esp_phy_test_start_stop(3);
    esp_phy_tx_contin_en(true);
    esp_phy_wifi_tx_tone(1, (uint32_t)n, TONE_BACKOFF);
    rom_stop_tx_tone(1);
    wr(TX_SAMPLE_REG, idle);
}

void IRAM_ATTR radio_tx_off(void)
{
    wr(TX_SAMPLE_REG, 0);
    rom_pbus_xpd_tx_off();
    ram_txcal_work_mode();
    wr(TX_FORCE_REG, rd(TX_FORCE_REG) & ~(15u << 15));
    rom_stop_tx_tone(0);
    rom_pbus_workmode();
}

/* 12 cycles of the 30 are the bus write itself; the rest reads the clock and the next word. */
uint32_t IRAM_ATTR __attribute__((noinline)) radio_play(const uint32_t *words, size_t n, uint32_t start,
                                                        uint32_t *late)
{
    uint32_t next = start, w = *words, over = 0;
    int32_t t, most = 0;
    const uint32_t *p = words + 1;
    volatile uint32_t *const out = (volatile uint32_t *)TX_SAMPLE_REG;
    const int32_t limit = (int32_t)SAMPLE_CYCLES / 2;
    size_t left = n;
    __asm__ volatile(
        "1:\n"
        "rsr.ccount %[t]\n"
        "sub %[t], %[t], %[next]\n"
        "bltz %[t], 1b\n"
        "s32i %[w], %[out], 0\n"
        "max %[most], %[most], %[t]\n"
        "l32i %[w], %[p], 0\n"
        "addi %[p], %[p], 4\n"
        "addi %[next], %[next], 30\n"
        "blt %[t], %[limit], 2f\n"
        "addi %[over], %[over], 1\n"
        "2:\n"
        "addi %[left], %[left], -1\n"
        "bnez %[left], 1b\n"
        : [t] "=&a"(t), [next] "+a"(next), [w] "+a"(w), [p] "+a"(p), [most] "+a"(most), [over] "+a"(over),
          [left] "+a"(left)
        : [out] "a"(out), [limit] "a"(limit)
        : "memory");
    if (late) *late += over;
    return (uint32_t)most;
}

/* ---------- receive ---------- */

void IRAM_ATTR radio_rx_on(void)
{
    rom_pbus_workmode();
    rom_pbus_xpd_tx_off();
    rom_pbus_xpd_rx_on(1);
    rom_set_rxclk_en(1);
    wr(FE_FORCE_REG, rd(FE_FORCE_REG) | 3u << 8);
    wr(GAIN_REG, rd(GAIN_REG) | GAIN_FORCE);
}

/* The receiver takes an index only if it is new and forced; right after forcing, the gain control may still set one of
 * its own. So call this at least 200 us after radio_rx_on(). */
void IRAM_ATTR radio_gain(unsigned index)
{
    gain = index < 28u ? 28u : index > 72u ? 72u : index;
    const uint32_t rest = (rd(GAIN_REG) & 0xffffffu) | GAIN_FORCE;
    wr(GAIN_REG, rest | (gain > 28u ? gain - 1u : gain + 1u) << 24);
    esp_rom_delay_us(5);
    wr(GAIN_REG, rest | gain << 24);
}

void IRAM_ATTR radio_capture_start(size_t n)
{
    const uint32_t ctrl = DUMP_16M | (uint32_t)n;
    wr(DUMP_CTRL_REG, 0);
    DPORT_WRITE_PERI_REG(OWNER_REG, (DPORT_READ_PERI_REG(OWNER_REG) & ~(3u << 5)) | 2u << 5);
    wr(DUMP_LANES_REG, 0x03020100u);
    wr(DUMP_CTRL_REG, ctrl | DUMP_RUN);
    wr(DUMP_CTRL_REG, ctrl | DUMP_RUN | DUMP_TRIGGER);
    wr(DUMP_CTRL_REG, ctrl | DUMP_RUN);
}

bool IRAM_ATTR radio_capture_wait(void)
{
    const uint32_t t0 = now();
    bool done;
    while (!(done = rd(DUMP_CTRL_REG) & DUMP_DONE) && now() - t0 < 1000u * CYCLES_PER_US) {}
    wr(DUMP_CTRL_REG, 0);
    esp_rom_delay_us(5);
    DPORT_WRITE_PERI_REG(OWNER_REG, DPORT_READ_PERI_REG(OWNER_REG) & ~(3u << 5));
    return done;
}
