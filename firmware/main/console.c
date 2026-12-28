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

static uint8_t *put(uint8_t *out, uint32_t value, unsigned n)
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

static void console_ending(const uint8_t *bits, uint8_t *out)
{
    uint8_t acc[6] = {0, 0, 0, 0, 0, 0};
    uint8_t c[6];
    for (unsigned k = 0; k < 6u; k++) c[k] = gf_c0[k];
    for (unsigned j = 0; j < 53u; j++) {
        uint8_t m = 0;
        for (unsigned p = 0; p < 8u; p++)
            m |= (bits[7u + 8u * j + p] & 1u) << p;
        if (m) for (unsigned k = 0; k < 6u; k++) acc[k] ^= gf_mul(m, c[k]);
        if (j + 1u < 53u) {
            const uint8_t t = c[5];
            uint8_t n[6];
            n[0] = gf_mul(gf_g[0], t);
            for (unsigned k = 1; k < 6u; k++) n[k] = c[k - 1u] ^ gf_mul(gf_g[k], t);
            for (unsigned k = 0; k < 6u; k++) c[k] = n[k];
        }
    }
    for (unsigned lane = 0; lane < 6u; lane++) {
        const uint8_t raw = gf_poly_to_byte(acc[lane] ^ gf_k[lane]);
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
    out = put(out, 0x0c, 5);
    out = put(out, c->linked, 1);
    out = put(out, 127, 7);                    /* no substitute channels in the next slots */
    out = put(out, c->word, 19);
    unsigned cover = COVER_SIZE - 8u;
    for (unsigned k = 0; k < 4u * 8u * SECTION_BYTES; k++) {
        const unsigned byte = k / 8u;
        const uint8_t v = byte < SECTION_BYTES ? c->section[byte]
                          : byte % SECTION_BYTES < 2u ? empty[byte % SECTION_BYTES] : 0;
        *out++ = (v >> (7u - k % 8u) & 1u) ^ (uint8_t)(COVER >> (63u - cover) & 1u);
        if (++cover == COVER_SIZE) cover = 0;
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
