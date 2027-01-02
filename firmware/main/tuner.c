/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover */
#include "tuner.h"

#include <stdlib.h>

#define BIAS_HZ  0                              /* what modem_rx reads for a controller packet exactly on frequency (simulated) */
#define CLOSE_HZ 4000
#define STEP     10                            /* at most at a time, so that the controller can follow */

static int within(int v, int limit) { return v > limit ? limit : v < -limit ? -limit : v; }

void tuner_start(tuner_t *t, int home, bool learned)
{
    *t = (tuner_t){.trim = within(home, TUNER_LIMIT), .home = within(home, TUNER_LIMIT), .learned = learned};
}

void tuner_connected(tuner_t *t) { t->moved = 0; }

void tuner_search(tuner_t *t)
{
    static const signed char beside[] = {0, -18, 18, -36, 36};
    if (t->fixed) return;
    t->waited++;
    t->trim = t->learned ? t->home : within(t->home + beside[t->waited / 2u % sizeof beside], TUNER_LIMIT);
}

bool tuner_measure(tuner_t *t, int offset_hz)
{
    const int off = offset_hz - BIAS_HZ;
    t->waited = 0;
    if (t->fixed) return false;
    if (abs(t->moved) >= 4) {
        /* The offset has to shrink by about the step. If it stays, the controller goes along, and there is nothing to find. */
        const int seen = (t->before - off) / 977;
        if (seen * (t->moved > 0 ? 1 : -1) * 2 < abs(t->moved)) {
            t->fixed = true;
            t->trim = t->home;
            return false;
        }
    }
    t->before = off;
    t->moved = 0;
    if (abs(off) > CLOSE_HZ) {
        const int to = within(t->trim + within(off / 977, STEP), TUNER_LIMIT);
        t->moved = to - t->trim;
        t->trim = to;
        return false;
    }
    const bool news = !t->learned || abs(t->trim - t->home) > 4;
    t->learned = true;
    if (news) t->home = t->trim;
    return news;
}
