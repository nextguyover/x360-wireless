/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover */
#include "led.h"

unsigned led_level(led_t state, uint32_t ms)
{
    switch (state) {
    case LED_WAITING:   return ms % 1000u < 500u ? LED_FULL : 0u;
    case LED_CONNECTED: return LED_FULL;
    case LED_SAVED:                            /* dark first, because it was steady before */
        return ms >= 900u || ms / 150u % 2u ? LED_FULL : 0u;
    case LED_PAIRING: {                        /* 1 s up, 1 s down. Squared, which looks even to the eye */
        const uint32_t at = ms % 2000u, up = at < 1000u ? at : 2000u - at;
        return up * up * LED_FULL / 1000000u;
    }
    default:            return 0u;
    }
}
