/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * Console packets as symbols, one per byte, and the hop rule. Portable C, no hardware.
 * Layout: README.md, "Console packets" and "Channel hopping". The 48-symbol ending is the measured parity. */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#define CONSOLE_A       511u
#define CONSOLE_B       479u
#define SECTION_BYTES   10u
#define PLACES          4u                     /* controllers at once, each with its own section and time */
/* The console sends plain carrier around its packets. */
#define CONSOLE_LEAD    23u
#define CONSOLE_TAIL    7u
#define CONSOLE_AROUND  (CONSOLE_LEAD + CONSOLE_TAIL)

typedef struct {
    uint32_t word;                             /* symbols 92-110, the hop register */
    uint32_t slot;                             /* symbols 75-76 repeat over three slots */
    bool pairing;                              /* symbol 78 */
    uint8_t free;                              /* symbols 82-84: the first free place, PLACES if there is none */
    uint8_t sections[PLACES][SECTION_BYTES];   /* before the fixed pattern is put on them. Zeros at the start: empty, sent as 7F C0 */
} console_t;

uint32_t console_step(uint32_t word);          /* the register one slot later */
static inline unsigned console_channel(uint32_t word, bool second)
{
    return ((word & 127u) % 41u + (second ? 20u : 0u)) % 41u;
}
unsigned console_packet(const console_t *c, bool second, uint8_t *bits);   /* returns the number of symbols */
unsigned console_burst(const console_t *c, bool second, uint8_t *bits);    /* the same with carrier (2) around it */
