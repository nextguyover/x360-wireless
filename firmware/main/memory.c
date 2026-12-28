/* SPDX-License-Identifier: GPL-3.0-or-later (with the linking exception in LICENSE-EXCEPTION.md)
 * From ESPIQ, Copyright (C) 2026 Andste82. The capture engine writes these banks, so the heap must never use them. */
#include "heap_memory_layout.h"

SOC_RESERVE_MEMORY_REGION(0x3ffe8000, 0x3fff8000, capture_banks);
