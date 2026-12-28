/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * What the light on the board shows. Portable C, no hardware. */
#pragma once
#include <stdint.h>

typedef enum {
    LED_OFF,                                   /* the radio is silent */
    LED_WAITING,                               /* for a paired controller: a slow blink, once a second */
    LED_PAIRING,                               /* ready to pair: fades in and out */
    LED_CONNECTED,                             /* steady */
    LED_SAVED,                                 /* three quick flashes, then the caller goes back to steady */
} led_t;

#define LED_FULL     255u
#define LED_SAVED_MS 1000u

/* The brightness, 0 to LED_FULL, this many ms after the state began. */
unsigned led_level(led_t state, uint32_t ms);
