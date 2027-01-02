/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover */
#include "modem.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

#ifdef ESP_PLATFORM
#include "esp_attr.h"
#else
#define IRAM_ATTR
#endif

#define PI 3.14159265f

/* ---------- transmit ---------- */

/* A symbol's samples depend on five bits (two before, two after) and on the phase the older ones have left, which is
 * a multiple of a quarter turn. */
_Static_assert(MODEM_TX_SPS == 6u, "modem_tx copies six");
#define NEAR 243u                              /* five symbols of three kinds: 0, 1 and plain carrier */
static uint32_t shapes[2][4][NEAR][MODEM_TX_SPS];
static volatile unsigned in_use;
static modem_tx_config_t tx;

static int clamp(int v) { return v > 511 ? 511 : v < -511 ? -511 : v; }

static uint32_t word(float amplitude, float phase)
{
    const int i = clamp((int)lrintf(amplitude * cosf(phase)) + tx.dc_i);
    const int q = clamp((int)lrintf(amplitude * sinf(tx.mirror ? -phase : phase)) + tx.dc_q);
    return ((uint32_t)i & 1023u) | ((uint32_t)q & 1023u) << 10;
}

/* Integral of the Gaussian-filtered unit pulse of one symbol, which begins at t = 0; goes from 0 to 1. */
static float ramp_of_symbol(float t)
{
    const float s = 0.2650f;                   /* sqrt(ln 2) / (2 pi BT) symbols, BT 0.5 */
    const float a = t / s, b = (t - 1.0f) / s;
    const float fa = a * 0.5f * (1.0f + erff(a * 0.70710678f)) + 0.39894228f * expf(-0.5f * a * a);
    const float fb = b * 0.5f * (1.0f + erff(b * 0.70710678f)) + 0.39894228f * expf(-0.5f * b * b);
    return s * (fa - fb);
}

void modem_tx_init(const modem_tx_config_t *config)
{
    uint32_t (*const shape)[NEAR][MODEM_TX_SPS] = shapes[!in_use];
    tx = *config;
    for (unsigned quarter = 0; quarter < 4; quarter++)
        for (unsigned near = 0; near < NEAR; near++)
            for (unsigned k = 0; k < MODEM_TX_SPS; k++) {
                const float t = ((float)k + 0.5f) / (float)MODEM_TX_SPS;
                float turns = (float)quarter;
                unsigned rest = near;
                for (int j = 2; j >= -2; j--, rest /= 3u)
                    if (rest % 3u != MODEM_CARRIER) turns += (rest % 3u ? 1.0f : -1.0f) * ramp_of_symbol(t - (float)j);
                shape[quarter][near][k] = word((float)tx.amplitude, turns * PI / 2.0f);
            }
    __sync_synchronize();
    in_use = !in_use;
}

uint32_t modem_tx_idle(void) { return ((uint32_t)tx.dc_i & 1023u) | ((uint32_t)tx.dc_q & 1023u) << 10; }

static int component(uint32_t v) { return (int)((v & 1023u) ^ 512u) - 512; }

static uint32_t scaled(uint32_t w, unsigned part, unsigned whole)
{
    const int i = (component(w) - tx.dc_i) * (int)part / (int)whole + tx.dc_i;
    const int q = (component(w >> 10) - tx.dc_q) * (int)part / (int)whole + tx.dc_q;
    return ((uint32_t)i & 1023u) | ((uint32_t)q & 1023u) << 10;
}

size_t IRAM_ATTR modem_tx(const uint8_t *bits, size_t n, uint32_t *words)
{
    if (!n || n > MODEM_MAX_BITS) return 0;
    uint32_t (*const shape)[NEAR][MODEM_TX_SPS] = shapes[in_use];
    uint32_t *out = words + MODEM_RAMP;
    unsigned quarter = 0;
    /* Beyond its ends the packet is continued with its first and its last bit. */
    unsigned near = bits[0] * 39u + (n > 1 ? bits[1] : bits[0]);       /* 39: three times the same, one place up */
    for (size_t k = 0; k < n; k++) {
        near = near % 81u * 3u + bits[k + 2 < n ? k + 2 : n - 1];
        const uint32_t *const from = shape[quarter][near];
        out[0] = from[0]; out[1] = from[1]; out[2] = from[2]; out[3] = from[3]; out[4] = from[4]; out[5] = from[5];
        out += MODEM_TX_SPS;
        const unsigned old = near / 81u;       /* the one that the next symbol no longer looks at */
        quarter = (quarter + (old == MODEM_CARRIER ? 0u : old ? 1u : 3u)) & 3u;
    }
    for (unsigned k = 0; k < MODEM_RAMP; k++) {
        words[k] = scaled(words[MODEM_RAMP], k + 1u, MODEM_RAMP + 1u);
        out[k] = scaled(out[-1], MODEM_RAMP - k, MODEM_RAMP + 1u);
    }
    return MODEM_TX_WORDS(n);
}

/* ---------- receive ---------- */

#define SPS        (MODEM_RX_SPS / 2u)         /* half rate: two capture words make one sample */
#define SEARCH     1024                        /* samples in which the sync word is looked for at one go */
_Static_assert(SPS == 6u, "the turns below are for six samples a symbol at 8 MS/s");

typedef struct { int i, q; } iq_t;

/* Capture words hold Q in bits 9:0 and I in bits 19:10. The two words of a sample are 22.5 degrees apart at 1 MHz, and adding
 * them as they are costs 2 % of the level. */
static inline __attribute__((always_inline)) iq_t sample(const uint32_t *words, int k)
{
    const uint32_t w0 = words[2 * k], w1 = words[2 * k + 1];
    return (iq_t){.i = (((int)(w0 << 12) >> 12) + ((int)(w1 << 12) >> 12)) >> 10,                       /* Q below it only rounds */
                  .q = ((int)(w0 << 22) >> 22) + ((int)(w1 << 22) >> 22)};
}

/* Three samples, each turned by 45 degrees against the next, so that the carrier 1 MHz above (side 1) or below (-1) adds up.
 * It is not brought to zero: between two sums 6 samples apart it turns by 270 degrees, between two 3 apart by 135, and the
 * decisions allow for that. */
static inline __attribute__((always_inline)) iq_t sum(iq_t a, iq_t b, iq_t c, int side)
{
    const int bi = (b.i - side * b.q) * 181 >> 8, bq = (b.q + side * b.i) * 181 >> 8;
    return (iq_t){.i = a.i + bi - side * c.q, .q = a.q + bq + side * c.i};
}

typedef struct { int16_t i, q; } sum_t;
static sum_t sums[SEARCH];

/* The turn over one symbol as two halves, without the factor of 0.71. Positive for a 1. */
static inline __attribute__((always_inline)) int32_t symbol(const sum_t *z, int side)
{
    const int di = z[0].i - z[6].i, dq = z[0].q - z[6].q, si = side * (z[0].i + z[6].i), sq = side * (z[0].q + z[6].q);
    return z[3].i * (dq - si) - z[3].q * (di + sq);
}

/* One stretch of the search: starts between samples first and last. Improves *best. */
static void IRAM_ATTR search(const uint32_t *words, int side, uint32_t sync, int first, int last, int64_t *best, modem_rx_t *r)
{
    static int32_t turn[SEARCH];
    const int tail = (int)((MODEM_SYNC_BITS - 1u) * SPS), turns = last - first + tail + 1;
    /* sums[n] is centred on word 2 (first + n + 1) - 1, so a symbol that begins at sample first + n spans sums n to n + 6. */
    iq_t c = sample(words, first > 0 ? first - 1 : 0), b = sample(words, first);
    for (int n = 0; n < turns + (int)SPS; n++) {
        const iq_t a = sample(words, first + n + 1), z = sum(a, b, c, side);
        sums[n] = (sum_t){(int16_t)z.i, (int16_t)z.q};
        c = b;
        b = a;
    }
    /* The last 32 decisions of every timing phase, against the sync word. Only near matches are scored. */
    uint32_t seen[SPS] = {0};
    unsigned phase = 0;
    for (int n = 0; n < turns; n++) {
        const int32_t v = turn[n] = symbol(sums + n, side);
        const uint32_t bits = seen[phase] = seen[phase] << 1 | (v > 0);
        if (++phase == SPS) phase = 0;
        if (n < tail) continue;
        uint32_t wrong = bits ^ sync;
        int errors = 0;
        while (wrong && errors < 4) {
            wrong &= wrong - 1u;
            errors++;
        }
        if (errors >= 4) continue;
        int64_t score = 0;
        const int32_t *t = turn + n - tail;
        for (uint32_t k = 1u << (MODEM_SYNC_BITS - 1u); k; k >>= 1, t += SPS) score += sync & k ? *t : -*t;
        if (score > *best) {
            *best = score;
            *r = (modem_rx_t){.found = true, .start = 2 * (first + n - tail), .sync_errors = errors};
        }
    }
}

/* Square root and arc tangent for small angles, without the library: that lies in the flash, and may have to be fetched. */
static inline float root(float v)
{
    union { float f; uint32_t u; } x = {v};
    x.u = (x.u >> 1) + 0x1fbd1df5u;            /* half the exponent */
    for (unsigned k = 0; k < 2u; k++) x.f = 0.5f * (x.f + v / x.f);
    return x.f;
}
static inline float angle(float x) { const float s = x * x; return x * (1.0f - s * (0.3333333f - s * (0.2f - s * 0.1f))); }

modem_rx_t IRAM_ATTR modem_rx(const uint32_t *words, size_t count, int if_mhz, uint32_t sync, size_t n, int from,
                              int to, uint8_t *bits)
{
    modem_rx_t r = {.sync_errors = 4};
    if (count > MODEM_RX_WORDS) count = MODEM_RX_WORDS;
    const int m = (int)(count / 2u), need = (int)(n * SPS), side = if_mhz < 0 ? -1 : 1;
    int first = from / 2, last = to / 2;
    if (first < 0) first = 0;
    if (last > m - need - (int)SPS - 3) last = m - need - (int)SPS - 3;
    if (n < MODEM_SYNC_BITS || last < first) return (modem_rx_t){0};

    const int stretch = SEARCH - (int)((MODEM_SYNC_BITS - 1u) * SPS) - (int)SPS;
    int64_t best = 0;
    for (int at = first; at <= last; at += stretch) search(words, side, sync, at, at + stretch - 1 < last ? at + stretch - 1 : last, &best, &r);
    if (!r.found) return r;

    /* From here one sum a symbol is enough. The turn over the whole symbol holds up better than its halves when the signal
     * fades: 89 % against 72 % of recorded controller packets came out intact. */
    int32_t power = 0, along = 0, across = 0;  /* all over 64 */
    int32_t lean = 0;                          /* tangent of what every turn has beyond 90 degrees, times 2^30 */
    const uint32_t *w = words + r.start;
#define AT(w) sum(sample(w, 1), sample(w, 0), sample((w) - 2, 0), side)
    iq_t z = r.start >= 2 ? AT(w) : sum(sample(w, 1), sample(w, 0), sample(w, 0), side);
    for (size_t b = 0; b < n; b++) {
        w += MODEM_RX_SPS;
        const iq_t y = AT(w);
        const int32_t re = z.i * y.i + z.q * y.q, im = z.i * y.q - z.q * y.i;
        /* The carrier has turned by 270 degrees, the symbol by 90 one way or the other. */
        const int32_t up = side * re, rest = -side * im;           /* sine and cosine of the symbol's own turn */
        /* A controller can be far off: one of four was 150 kHz away, which is 41 degrees a symbol. The sync word is known, so it
         * tells by how much, and the decisions after it allow for that. */
        const bool one = b < MODEM_SYNC_BITS ? sync >> (MODEM_SYNC_BITS - 1u - b) & 1u : up > (int32_t)((int64_t)rest * lean >> 30);
        bits[b] = one;
        along += (one ? up : -up) >> 6;
        across += (one ? -rest : rest) >> 6;                       /* what the turn lacks or has beyond 90 degrees, upwards positive */
        if (b == MODEM_SYNC_BITS - 1u && along > 0) {
            const float t = (float)across / (float)along;
            lean = (int32_t)((t > 1.0f ? 1.0f : t < -1.0f ? -1.0f : t) * 1073741824.0f);
        }
        power += (z.i * z.i + z.q * z.q) >> 6;
        z = y;
    }
#undef AT
    r.level = (int)(root((float)power * 64.0f / (float)n) / 5.88f);
    if (along) r.offset_hz = (int)(angle((float)across / (float)along) * (1333333.0f / (2.0f * PI)));
    return r;
}
