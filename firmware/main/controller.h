/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * Packets of the controller. Portable C, no hardware. Layout: README.md, "Controller packets". */
#pragma once
#include <stdbool.h>
#include <stdint.h>

/* The first 32 symbols alternate and fit at many places, so the search begins at symbol 28. */
#define CONTROLLER_SYNC   0x516759c3u          /* symbols 28-59 */
#define CONTROLLER_FIRST  28u
#define CONTROLLER_END    328u                 /* the symbols after this are weak */
#define CONTROLLER_BITS   (CONTROLLER_END - CONTROLLER_FIRST)

typedef enum { FRAME_OTHER, FRAME_FILLER, FRAME_REPORT, FRAME_CHATPAD } frame_kind_t;

/* Values of type when kind is FRAME_OTHER. */
#define TYPE_REQUEST  0x90u                    /* opening 6 */
#define TYPE_SECOND   0xe5u                    /* opening 6 */
#define TYPE_JOIN     0x91u                    /* opening 15 */
#define TYPE_GOODBYE  0xd5u                    /* opening 15 */

#define CHATPAD_FIRST 18u                      /* in the body of a chatpad's packet: its five bytes */
#define CHATPAD_BYTES 5u

typedef struct {
    uint8_t raw[41];                           /* symbols 0-327. The first 28 are not looked at and stay 0 */
    uint8_t kind, opening, type;               /* type: symbols 88-95, opening: 60-63 */
    uint8_t body[23];                          /* symbols 96-279 without their mask */
    uint8_t wrong;                             /* symbols that differ where the contents are known */
    uint8_t fixed;                             /* bytes repaired with the packet's own parity */
    bool intact;                               /* the parity fits, if need be after the repair */
} frame_t;

/* Reads a packet, checks its Reed-Solomon parity and repairs up to two bytes. */
void controller_read(const uint8_t *bits, int sync_errors, frame_t *f);   /* bits from CONTROLLER_FIRST on */
