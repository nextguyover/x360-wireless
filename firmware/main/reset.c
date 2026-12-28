/* SPDX-License-Identifier: GPL-3.0-or-later (with the linking exception in LICENSE-EXCEPTION.md)
 *
 * From ESPIQ (firmware/chips/esp32/reset.c), Copyright (C) 2026 Andste82, shortened. The one way to restart: the RTC
 * watchdog with a reset of the RTC domain. After the radio test init the usual ways hang with the transmitter still
 * on, and any smaller reset leaves a carrier. In RAM and without calls into the flash. */
#include "radio.h"

#include "esp_attr.h"
#include "esp_cpu.h"
#include "hal/cpu_utility_ll.h"
#include "hal/rwdt_ll.h"
#include "xtensa/xtruntime.h"

#define RESET_TICKS 1500u        /* of the slow clock, about 150 kHz: 10 ms */

void IRAM_ATTR radio_reset(void)
{
    XTOS_SET_INTLEVEL(15);
    cpu_utility_ll_stall_cpu(esp_cpu_get_core_id() ? 0 : 1);      /* it could feed the watchdog */
    rtc_cntl_dev_t *const w = RWDT_DEV_GET();
    rwdt_ll_write_protect_disable(w);
    rwdt_ll_disable(w);
    rwdt_ll_feed(w);
    rwdt_ll_disable_stage(w, WDT_STAGE1);
    rwdt_ll_disable_stage(w, WDT_STAGE2);
    rwdt_ll_disable_stage(w, WDT_STAGE3);
    rwdt_ll_set_procpu_reset_en(w, true);
    rwdt_ll_set_appcpu_reset_en(w, true);
    rwdt_ll_set_cpu_reset_length(w, WDT_RESET_SIG_LENGTH_3_2us);
    rwdt_ll_set_sys_reset_length(w, WDT_RESET_SIG_LENGTH_3_2us);
    rwdt_ll_config_stage(w, WDT_STAGE0, RESET_TICKS, WDT_STAGE_ACTION_RESET_RTC);
    rwdt_ll_enable(w);
    rwdt_ll_feed(w);
    rwdt_ll_write_protect_enable(w);
    for (;;) {}
}

void __wrap_esp_restart(void);
void __wrap_panicHandler(void *frame);
void __wrap_xt_unhandled_exception(void *frame);
void __wrap_esp_system_abort(const char *details);

void IRAM_ATTR __wrap_esp_restart(void) { radio_reset(); }
void IRAM_ATTR __wrap_panicHandler(void *frame) { (void)frame; radio_reset(); }
void IRAM_ATTR __wrap_xt_unhandled_exception(void *frame) { (void)frame; radio_reset(); }
void IRAM_ATTR __wrap_esp_system_abort(const char *details) { (void)details; radio_reset(); }
