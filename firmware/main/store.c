/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover */
#include "store.h"

#include "host.h"
#include "nvs.h"
#include "nvs_flash.h"

#define VERSION 1u

void store_load(store_t *s)
{
    nvs_handle_t h;
    size_t n = sizeof *s;
    const esp_err_t e = nvs_flash_init();
    if (e == ESP_ERR_NVS_NO_FREE_PAGES || e == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    bool good = false;
    if (nvs_open("host", NVS_READONLY, &h) == ESP_OK) {
        good = nvs_get_blob(h, "state", s, &n) == ESP_OK && n == sizeof *s && s->version == VERSION && s->pairs <= LINK_PAIRED;
        nvs_close(h);
    }
    if (!good) *s = (store_t){.version = VERSION};
}

bool store_save(const store_t *s)
{
    nvs_handle_t h;
    bool good = false;
    host_share(true);                          /* before the first call: opening reads the flash */
    if (nvs_open("host", NVS_READWRITE, &h) == ESP_OK) {
        good = nvs_set_blob(h, "state", s, sizeof *s) == ESP_OK && nvs_commit(h) == ESP_OK;
        nvs_close(h);
    }
    host_share(false);
    return good;
}
