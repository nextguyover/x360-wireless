/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * GMSK modem: bits to converter words at 8 MS/s, and 16 MS/s capture words back to bits. Portable C, no hardware.
 *
 * 1.3333 Msymbol/s, modulation index 0.5, BT 0.5. One symbol is 6 transmit samples or 12 receive samples.
 */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define MODEM_TX_SPS     6u                    /* 30 CPU cycles per sample at 240 MHz */
#define MODEM_RX_SPS     12u
#define MODEM_RAMP       6u                    /* samples of rise before the packet, and of fall after it */
#define MODEM_MAX_BITS   544u
#define MODEM_CARRIER    2u                    /* in place of a bit: one symbol of plain carrier */
#define MODEM_TX_WORDS(bits) ((bits) * MODEM_TX_SPS + 2u * MODEM_RAMP)
#define MODEM_RX_WORDS   8192u                 /* longest capture */
#define MODEM_SYNC_BITS  32u

typedef struct {
    int amplitude;                             /* converter steps, 1 to 511 */
    int dc_i, dc_q;                            /* added to every sample, against carrier leakage */
    bool mirror;                               /* swaps the sign of the frequency */
} modem_tx_config_t;

typedef struct {
    bool found;
    int start;                                 /* first capture word of the packet */
    int sync_errors;
    int offset_hz;                             /* of the carrier from where it was expected */
    int level;                                 /* mean amplitude in converter steps */
} modem_rx_t;

/* Has to run again after every change of the settings. It may do so while the other core sends: the new samples count
 * from the next packet on. */
void modem_tx_init(const modem_tx_config_t *config);

/* bits: one per byte, 0, 1 or MODEM_CARRIER. Writes MODEM_TX_WORDS(n) words; the packet begins MODEM_RAMP words in. */
size_t modem_tx(const uint8_t *bits, size_t n, uint32_t *words);
uint32_t modem_tx_idle(void);                  /* the word for "no signal" */

/* Looks for a packet of n bits that begins with sync (first bit highest), between words from and to.
 * The carrier is expected if_hz (a multiple of 1 MHz) above the tuned frequency. */
modem_rx_t modem_rx(const uint32_t *words, size_t count, int if_mhz, uint32_t sync, size_t n, int from, int to,
                    uint8_t *bits);
