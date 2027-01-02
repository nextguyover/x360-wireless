/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover */
#include "console.h"

#ifdef ESP_PLATFORM
#include "esp_attr.h"
#else
#define IRAM_ATTR
#endif

static const uint8_t opening[] = "010101010101010101010101010101011101001100010100110110111110001100111000011";
/* The 62 symbols that lie over the sections again and again. */
#define COVER 0xcd215d8865bd44efull
#define COVER_SIZE 62u

uint32_t IRAM_ATTR console_step(uint32_t word)
{
    const uint32_t before = (word & 127u) % 41u;
    for (int n = 0; n < 19; n++) {
        uint32_t x = word & (1u << 18 | 1u << 16 | 1u << 15 | 1u << 14 | 1u << 12 | 1u << 9 | 1u << 8 | 1u << 6 | 3u);
        x ^= x >> 16;
        x ^= x >> 8;
        x ^= x >> 4;
        x ^= x >> 2;
        x ^= x >> 1;
        word = (x & 1u) << 18 | word >> 1;
        if ((word & 127u) < 123u && (word & 127u) % 41u != before) break;
    }
    return word;
}

static inline uint8_t *put(uint8_t *out, uint32_t value, unsigned n)
{
    while (n--) *out++ = value >> n & 1u;
    return out;
}

/* Console ending: 6 Reed-Solomon parity bytes, README.md, "Error correction". */
static const uint8_t gf_phi[8] = {0x01, 0x8E, 0x47, 0xAD, 0xD8, 0x6C, 0x36, 0x1B};
static const uint8_t gf_g[6] = {0xC1, 0xED, 0xC1, 0x66, 0xB5, 0x3F};
static const uint8_t gf_c0[6] = {0x7A, 0xA3, 0x7D, 0x80, 0x20, 0xCC};
static const uint8_t gf_k[6] = {0x47, 0x55, 0x70, 0xFE, 0x34, 0x92};

static uint8_t gf_mul(uint8_t a, uint8_t b)
{
    uint8_t r = 0;
    while (b) {
        if (b & 1u) r ^= a;
        b >>= 1;
        const uint8_t hi = a & 0x80u;
        a <<= 1;
        if (hi) a ^= 0x71u;
    }
    return r;
}

static uint8_t gf_poly_to_byte(uint8_t c)
{
    uint8_t y = 0;
    for (unsigned k = 0; k < 8u; k++)
        if (c >> k & 1u) y ^= gf_phi[k];
    return y;
}

/* Times t of the generator, and m times the start: six bytes each, the first one lowest. */
static uint64_t gf_step[256], gf_start[256];

static void gf_tables(void)
{
    for (unsigned v = 0; v < 256u; v++) {
        uint64_t step = 0, start = 0;
        for (unsigned k = 0; k < 6u; k++) {
            step |= (uint64_t)gf_mul(gf_g[k], (uint8_t)v) << 8u * k;
            start |= (uint64_t)gf_mul(gf_c0[k], (uint8_t)v) << 8u * k;
        }
        gf_step[v] = step;
        gf_start[v] = start;
    }
}

static void IRAM_ATTR console_ending(const uint8_t *bits, uint8_t *out)
{
    if (!gf_step[1]) gf_tables();
    uint64_t acc = 0;
    for (unsigned j = 53u; j--;) {             /* the last byte has the highest power */
        const uint8_t *const b = bits + 7u + 8u * j;
        const unsigned m = b[0] | b[1] << 1 | b[2] << 2 | b[3] << 3 | b[4] << 4 | b[5] << 5 | b[6] << 6 | b[7] << 7;
        acc = (acc << 8 & 0xffffffffffffull) ^ gf_step[acc >> 40 & 255u] ^ gf_start[m];
    }
    for (unsigned lane = 0; lane < 6u; lane++) {
        const uint8_t raw = gf_poly_to_byte((uint8_t)(acc >> 8u * lane) ^ gf_k[lane]);
        out = put(out, raw, 8);
    }
}

unsigned IRAM_ATTR console_packet(const console_t *c, bool second, uint8_t *bits)
{
    static const uint8_t cycle[3] = {2, 1, 0};
    static const uint8_t empty[2] = {0x7f, 0xc0};          /* 0111111111, then zeros */
    uint8_t *out = bits;
    for (unsigned k = 0; k < sizeof opening - 1u; k++) *out++ = opening[k] & 1u;
    out = put(out, cycle[c->slot % 3u], 2);
    out = put(out, second, 1);
    out = put(out, c->pairing, 1);
    out = put(out, 3, 3);
    out = put(out, c->free, 3);
    out = put(out, 127, 7);                    /* no substitute channels in the next slots */
    out = put(out, c->word, 19);
    unsigned cover = COVER_SIZE - 8u;
    for (unsigned k = 0; k < 4u * SECTION_BYTES; k++) {
        const unsigned byte = k % SECTION_BYTES;
        const uint8_t *const from = c->sections[k / SECTION_BYTES];
        unsigned v = !from[0] && !from[1] ? (byte < 2u ? empty[byte] : 0u) : from[byte];
        /* Eight symbols of the sequence, which begins again after the 62nd. */
        v ^= (unsigned)((cover <= 56u ? COVER >> (56u - cover) : COVER << (cover - 56u) | COVER >> (118u - cover)) & 255u);
        cover = cover + 8u >= COVER_SIZE ? cover + 8u - COVER_SIZE : cover + 8u;
        out[0] = v >> 7 & 1u; out[1] = v >> 6 & 1u; out[2] = v >> 5 & 1u; out[3] = v >> 4 & 1u;
        out[4] = v >> 3 & 1u; out[5] = v >> 2 & 1u; out[6] = v >> 1 & 1u; out[7] = v & 1u;
        out += 8;
    }
    console_ending(bits, out);
    out += 48u;
    if (!second) for (unsigned k = 0; k < 4u; k++) out = put(out, 0xc3, 8);
    return (unsigned)(out - bits);
}

unsigned IRAM_ATTR console_burst(const console_t *c, bool second, uint8_t *bits)
{
    uint8_t *out = bits;
    for (unsigned k = 0; k < CONSOLE_LEAD; k++) *out++ = 2;
    out += console_packet(c, second, out);
    for (unsigned k = 0; k < CONSOLE_TAIL; k++) *out++ = 2;
    return (unsigned)(out - bits);
}
