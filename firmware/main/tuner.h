/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * Finds the frequency setting. Every crystal is a little off, and the controller serves as the reference: host and controller have
 * to agree with each other, not with a standard. Portable C, no hardware. Steps are 1/1024 MHz. */
#pragma once
#include <stdbool.h>

#define TUNER_LIMIT   60                       /* 25 millionths, more than two ordinary crystals differ */
#define TUNER_PACKETS 250u                     /* one measurement */

typedef struct {
    int trim;                                  /* in use */
    int home;                                  /* the last one that proved right. Remembered over a reset */
    bool learned;                              /* home comes from a controller */
    bool fixed;                                /* the controller follows the host, or somebody chose a trim */
    int before, moved;                         /* the last offset, and the step taken after it */
    unsigned waited;
} tuner_t;

void tuner_start(tuner_t *t, int home, bool learned);
/* Every second without a controller. Looks on both sides of home until one has been learned. */
void tuner_search(tuner_t *t);
/* The mean offset of the controller's carrier over TUNER_PACKETS packets, in Hz. True if home has changed and should be kept. */
bool tuner_measure(tuner_t *t, int offset_hz);
void tuner_connected(tuner_t *t);              /* a new connection */
