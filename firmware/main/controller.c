/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover */
#include "controller.h"

#include <string.h>

#ifdef ESP_PLATFORM
#include "esp_attr.h"
#else
#define IRAM_ATTR
#endif

static const uint8_t mask[23] = {0xcd, 0x21, 0x5d, 0x88, 0x65, 0xbd, 0x44, 0xef, 0x34, 0x85, 0x76, 0x21,
                                 0x96, 0xf5, 0x13, 0xbc, 0xd2, 0x15, 0xd8, 0x86, 0x5b, 0xd4, 0x4e};

/* The parity is that of the console packets (README.md, "Error correction"): GF(256) with 0x171, roots t^0 to t^5. The first
 * symbol of a byte is its lowest bit, and the last byte has the highest power. */
#define CODED_FIRST 4u
#define CODED       (41u - CODED_FIRST)
static const uint8_t residue[6] = {0x19, 0xd6, 0x93, 0x31, 0x99, 0xc4};    /* of every good packet, from its fixed parts */
static uint8_t power[510], place[256], mirrored[256];

static void tables(void)
{
    for (unsigned k = 0; k < 256u; k++) {
        unsigned r = 0;
        for (unsigned b = 0; b < 8u; b++) r |= (k >> b & 1u) << (7u - b);
        mirrored[k] = (uint8_t)r;
    }
    unsigned v = 1;
    for (unsigned k = 0; k < 255u; k++) {
        power[k] = power[k + 255u] = (uint8_t)v;
        place[v] = (uint8_t)k;
        v = v << 1 ^ (v & 128u ? 0x171u : 0u);
    }
}

static inline uint8_t times(uint8_t a, uint8_t b) { return a && b ? power[place[a] + place[b]] : 0; }
static inline uint8_t over(uint8_t a, uint8_t b) { return a ? power[place[a] + 255u - place[b]] : 0; }

static inline uint8_t reversed(uint8_t v) { return mirrored[v]; }

/* The number of bytes repaired, or -1. Three would be possible, but would turn more noise into packets. */
static int IRAM_ATTR repair(uint8_t *raw)
{
    uint8_t s[6];
    if (!power[0]) tables();
    uint8_t r[CODED];
    for (unsigned j = 0; j < CODED; j++) r[j] = reversed(raw[CODED_FIRST + j]);
    for (unsigned k = 0; k < 6u; k++) {
        uint8_t v = 0;
        for (unsigned j = CODED; j--;) v = (v ? power[place[v] + k] : 0) ^ r[j];
        s[k] = v ^ residue[k];
    }
    if (!(s[0] | s[1] | s[2] | s[3] | s[4] | s[5])) return 0;
    if (s[0] && s[1]) {                        /* one byte: every residue is the one before times its position */
        const uint8_t x = over(s[1], s[0]);
        bool fits = place[x] < CODED;
        for (unsigned k = 1; k < 5u && fits; k++) fits = times(s[k], x) == s[k + 1u];
        if (fits) {
            raw[CODED_FIRST + place[x]] ^= reversed(s[0]);
            return 1;
        }
    }
    const uint8_t det = times(s[1], s[1]) ^ times(s[0], s[2]);
    if (!det) return -1;
    const uint8_t sum = over(times(s[1], s[2]) ^ times(s[0], s[3]), det);
    const uint8_t product = over(times(s[1], s[3]) ^ times(s[2], s[2]), det);
    for (unsigned k = 0; k < 4u; k++)
        if ((times(sum, s[k + 1u]) ^ times(product, s[k])) != s[k + 2u]) return -1;
    for (unsigned a = 0; a < CODED; a++) {
        const uint8_t xa = power[a], xb = sum ^ xa;
        if (times(xa, xb) != product) continue;
        if (!xb || xa == xb || place[xb] >= CODED) return -1;
        const uint8_t eb = over(s[1] ^ times(s[0], xa), xa ^ xb), ea = s[0] ^ eb;
        if (!ea || !eb) return -1;
        raw[CODED_FIRST + a] ^= reversed(ea);
        raw[CODED_FIRST + place[xb]] ^= reversed(eb);
        return 2;
    }
    return -1;
}

void IRAM_ATTR controller_read(const uint8_t *bits, int sync_errors, frame_t *f)
{
    memset(f, 0, sizeof *f);
    for (unsigned k = CONTROLLER_FIRST; k < CONTROLLER_END; k++)
        f->raw[k / 8u] |= (uint8_t)(bits[k - CONTROLLER_FIRST] << (7u - k % 8u));
    const int fixed = repair(f->raw);
    f->fixed = (uint8_t)(fixed > 0 ? fixed : 0);
    f->opening = f->raw[7] & 15u;
    f->type = f->raw[11];
    /* Symbols 63, 91, 94 and 95 tell the two frequent kinds. */
    const unsigned tag = (f->opening & 1u) << 3 | (f->type >> 4 & 1u) << 2 | (f->type & 3u);
    f->kind = tag == 7u ? (f->opening & 2u ? FRAME_CHATPAD : FRAME_FILLER) : tag == 8u ? FRAME_REPORT : FRAME_OTHER;
    for (unsigned k = 0; k < sizeof f->body; k++) f->body[k] = f->raw[12u + k] ^ mask[k];
    unsigned wrong = fixed < 0 ? (unsigned)sync_errors : 0u;
    /* A filler is all zeros, a report ends with them, and a chatpad's packet begins with them. */
    const unsigned zero = f->kind == FRAME_REPORT ? 12u : f->kind == FRAME_OTHER ? 20u : 0u;
    const unsigned end = f->kind == FRAME_CHATPAD ? CHATPAD_FIRST : sizeof f->body;
    for (unsigned k = zero; k < end; k++) wrong += (unsigned)__builtin_popcount(f->body[k]);
    f->wrong = (uint8_t)(wrong > 255u ? 255u : wrong);
    f->intact = fixed >= 0;
}
