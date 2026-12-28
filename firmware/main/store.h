/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * What the host remembers. Saved to the flash at once, also during a live run. */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#include "link.h"

typedef struct {
    uint8_t version, pairs, learned;
    int8_t trim;
    uint8_t paired[LINK_PAIRED][8];
} store_t;

void store_load(store_t *s);                   /* at the start, before the radio. Empty if there is nothing */
bool store_save(const store_t *s);
