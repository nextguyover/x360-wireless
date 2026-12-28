/* SPDX-License-Identifier: GPL-3.0-or-later (with the linking exception in LICENSE-EXCEPTION.md)
 * Changes: Copyright (C) 2026 nextguyover
 *
 * The ESP32's radio without its modems: tuning, the transmit chain, raw capture, watchdog.
 * Register facts and sequences: docs/HARDWARE-ACCESS-ESP32.md in the ESPIQ repository. */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

#include "esp_cpu.h"

#define CYCLES_PER_US   240u
#define RADIO_MHZ_MIN   2400
#define RADIO_MHZ_MAX   2483
#define RADIO_AMPLITUDE_MAX 100

/* The two halves of the capture memory, 8192 words each. */
#define RADIO_CAPTURE   ((uint32_t *)0x3ffe8000)
#define RADIO_WORDS     ((uint32_t *)0x3fff0000)
#define RADIO_BANK      8192u

static inline uint32_t now(void) { return esp_cpu_get_cycle_count(); }
static inline void wait_until(uint32_t t) { while ((int32_t)(now() - t) < 0) {} }

/* Starts the radio. Its calibration emits short tones, so this runs only on command. False if it failed. */
bool radio_start(void);
bool radio_started(void);

void radio_trim(int steps);                    /* added to every frequency, in 1/1024 MHz */
void radio_tune(int mhz, int khz);             /* both chains stay as they are */
void radio_channel(int mhz);                   /* the vendor's channel set-up, for the channel next to mhz */

/* Transmit chain. Between on and off the carrier leaks a little even without samples. */
void radio_tx_on(uint32_t idle);
void radio_tx_on_vendor(int mhz, uint32_t idle);   /* the longer sequence of the vendor's test tone */
void radio_tx_off(void);
/* Writes a word every 30 cycles, the first at cycle start. Interrupts have to be masked. Returns the largest delay in
 * cycles, and how many writes came more than half a sample late. */
uint32_t radio_play(const uint32_t *words, size_t n, uint32_t start, uint32_t *late);

void radio_rx_on(void);
void radio_gain(unsigned index);               /* 28 to 72 */
void radio_capture_start(size_t n);            /* 16 MS/s into RADIO_CAPTURE, n up to 8192 */
bool radio_capture_wait(void);

void radio_watchdog(uint32_t ms);
void radio_feed(void);
void radio_reset(void) __attribute__((noreturn));
