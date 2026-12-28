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
        memcpy(out, shape[quarter][near], sizeof shapes[0][0][0]);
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

#define HALF_RATE  (MODEM_RX_WORDS / 2u)
#define SPS        (MODEM_RX_SPS / 2u)

/* The turn over one symbol, as two halves. z[k] is centred on word 2 k - 1, so a symbol that begins at half-rate sample
 * s spans z[s + 1] to z[s + 7]. */
static inline __attribute__((always_inline)) int32_t symbol(const int16_t *zi, const int16_t *zq, int k)
{
    return (zi[k] - zi[k + 6]) * zq[k + 3] - (zq[k] - zq[k + 6]) * zi[k + 3];
}

/* Capture words hold Q in bits 9:0 and I in bits 19:10. */
modem_rx_t IRAM_ATTR modem_rx(const uint32_t *words, size_t count, int if_mhz, uint32_t sync, size_t n, int from,
                              int to, uint8_t *bits)
{
    static int16_t zi[HALF_RATE], zq[HALF_RATE];
    static const int8_t wave[16] = {64, 59, 45, 24, 0, -24, -45, -59, -64, -59, -45, -24, 0, 24, 45, 59};
    modem_rx_t r = {0};
    if (count > MODEM_RX_WORDS) count = MODEM_RX_WORDS;
    const int m = (int)(count / 2u), need = (int)(n * SPS);
    int first = from / 2, last = to / 2;
    if (first < 0) first = 0;
    if (last > m - need - (int)SPS - 3) last = m - need - (int)SPS - 3;
    if (n < MODEM_SYNC_BITS || last < first) return r;

    /* To the middle of the band at 8 MS/s, then three samples summed. */
    int16_t turn[8][4];                        /* cosine and sine for both words of a sample */
    for (int k = 0; k < 8; k++)
        for (int j = 0; j < 2; j++) {
            const unsigned a = (unsigned)((2 * k + j) * if_mhz) & 15u;
            turn[k][2 * j] = wave[a];
            turn[k][2 * j + 1] = wave[(a + 12u) & 15u];
        }
    const int begin = first, end = last + need + (int)SPS + 3;
    int pi = 0, pq = 0, oi = 0, oq = 0;
    for (int k = begin; k < end; k++) {
        const int16_t *const t = turn[k & 7];
        const uint32_t w0 = words[2 * k], w1 = words[2 * k + 1];
        const int q0 = (int)(w0 << 22) >> 22, i0 = (int)(w0 << 12) >> 22;
        const int q1 = (int)(w1 << 22) >> 22, i1 = (int)(w1 << 12) >> 22;
        const int si = (i0 * t[0] + q0 * t[1] + i1 * t[2] + q1 * t[3]) >> 6;
        const int sq = (q0 * t[0] - i0 * t[1] + q1 * t[2] - i1 * t[3]) >> 6;
        zi[k] = (int16_t)(si + pi + oi);
        zq[k] = (int16_t)(sq + pq + oq);
        oi = pi; oq = pq; pi = si; pq = sq;
    }

    /* The last 32 decisions of every timing phase, against the sync word. Only near matches are scored. */
    int64_t best = 0;
    uint32_t seen_bits[SPS] = {0};
    const int tail = (int)((MODEM_SYNC_BITS - 1u) * SPS);
    r.sync_errors = 4;
    unsigned phase = 0;
    for (int e = first; e <= last + tail; e++) {
        const uint32_t now_bits = seen_bits[phase] = seen_bits[phase] << 1 | (symbol(zi, zq, e + 1) > 0);
        if (++phase == SPS) phase = 0;
        const int s = e - tail;
        if (s < first) continue;
        uint32_t wrong = now_bits ^ sync;
        int errors = 0;
        while (wrong && errors < 4) {
            wrong &= wrong - 1u;
            errors++;
        }
        if (errors >= 4) continue;
        int64_t score = 0;
        for (unsigned b = 0; b < MODEM_SYNC_BITS; b++) {
            const int32_t v = symbol(zi, zq, s + 1 + (int)(b * SPS));
            score += sync >> (MODEM_SYNC_BITS - 1u - b) & 1u ? v : -(int64_t)v;
        }
        if (score > best) {
            best = score;
            r = (modem_rx_t){.found = true, .start = 2 * s, .sync_errors = errors};
        }
    }
    if (!r.found) return r;

    int64_t mean[2] = {0, 0}, power = 0;
    int seen[2] = {0, 0};
    for (size_t b = 0; b < n; b++) {
        const int k = r.start / 2 + 1 + (int)(b * SPS);
        const int32_t x = symbol(zi, zq, k);
        /* The turn over the whole symbol holds up better than its halves when the signal fades: 89 % against 72 % of
         * recorded controller packets came out intact. */
        bits[b] = zi[k] * zq[k + 6] - zq[k] * zi[k + 6] > 0;
        mean[x > 0] += x;
        seen[x > 0]++;
        power += zi[k] * zi[k] + zq[k] * zq[k];
    }
    r.level = (int)(sqrtf((float)power / (float)n) / 6.0f);
    /* Each half turns by 45 degrees plus the error: the sum of sines, relative to the power, gives the angle. */
    if (seen[0] && seen[1] && power) {
        const float unit = 2.0f * (float)power / (float)n;
        const float up = (float)mean[1] / (float)seen[1] / unit, down = (float)mean[0] / (float)seen[0] / unit;
        r.offset_hz = (int)((up + down) / 2.0f / 0.70710678f * 1333333.0f / PI);
    }
    return r;
}
