/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * Text commands on UART0, 921600 baud, one per line. The answer ends with a line OK or ERR. See ../README.md.
 * After a reset the radio is off, and nothing is transmitted without a command. */
#include <inttypes.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "driver/ledc.h"
#include "driver/uart.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "host.h"
#include "led.h"
#include "console.h"
#include "modem.h"
#include "radio.h"
#include "store.h"
#include "tuner.h"

#define PORT        UART_NUM_0
#define BAUD        921600
#define LED_PIN     2                          /* the blue light of a DevKit V1. Other boards may differ */
#define FEED_MS     200                        /* the watchdog bites after 1000 */
#define SILENT_MS   3000                       /* a live run ends when the PC has said nothing for this long */
#define VERSION     "x360-wireless " FIRMWARE_VERSION

static modem_tx_config_t tx = {.amplitude = 100};
static unsigned gain = 54, lead_us = 400;
static uint8_t mine[8];
static bool named;
static store_t store;
static tuner_t tuner;

static void __attribute__((format(printf, 1, 2))) say(const char *format, ...)
{
    char text[256];
    va_list a;
    va_start(a, format);
    const int n = vsnprintf(text, sizeof text, format, a);
    va_end(a);
    if (n > 0) uart_write_bytes(PORT, text, (size_t)n < sizeof text ? (size_t)n : sizeof text - 1u);
}

/* The light is driven by hardware, so it costs the other core nothing. It is written only when it changes. */
static void light_init(void)
{
    const ledc_timer_config_t t = {.speed_mode = LEDC_LOW_SPEED_MODE, .duty_resolution = LEDC_TIMER_8_BIT, .timer_num = LEDC_TIMER_0,
                                   .freq_hz = 5000, .clk_cfg = LEDC_AUTO_CLK};
    const ledc_channel_config_t c = {.gpio_num = LED_PIN, .speed_mode = LEDC_LOW_SPEED_MODE, .channel = LEDC_CHANNEL_0,
                                     .timer_sel = LEDC_TIMER_0, .duty = 0};
    ledc_timer_config(&t);
    ledc_channel_config(&c);
}

static unsigned light;                         /* its brightness now */

static void show_light(led_t state)
{
    static led_t was;
    static int64_t since, next;
    const int64_t t = esp_timer_get_time();
    if (state != was) {
        was = state;
        since = t;
    } else if (t < next) return;
    next = t + 20000;
    const unsigned level = led_level(state, (uint32_t)((t - since) / 1000));
    if (level == light) return;
    light = level;
    /* 8 bits: 256 is always on, without gaps. */
    ledc_set_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0, level == LED_FULL ? 256u : level);
    ledc_update_duty(LEDC_LOW_SPEED_MODE, LEDC_CHANNEL_0);
}

/* The watchdog is fed only as long as this core runs and the other one makes progress. */
static void feed(void)
{
    static uint32_t seen;
    static int64_t moved;
    if (!radio_started()) return;
    const int64_t t = esp_timer_get_time();
    if (!host_busy() || host_beat != seen) moved = t;
    seen = host_beat;
    if (t - moved < 700000) radio_feed();
}

static void hex(const uint8_t *v, unsigned n)
{
    char text[2u * sizeof((frame_t *)0)->raw + 1u];
    for (unsigned k = 0; k < n; k++) snprintf(text + 2u * k, 3, "%02x", v[k]);
    say("%s", text);
}

static void show(void)
{
    const host_stats_t *const s = &host_stats;
    say("RUN slots %" PRIu32 " sent %" PRIu32 " skipped %" PRIu32 " late %" PRIu32 " worst %" PRIu32
        " capture_failed %d state %d end %d joins %" PRIu32 "\n",
        s->slots, s->sent, s->skipped, s->late_samples, s->worst_sample, s->capture_failed, s->state, s->end,
        s->joins);
    say("TIME tune %.1f tx_off %.1f rx_on %.1f decode %.1f prepare %.1f us\n", s->tune / 240.0, s->tx_off / 240.0,
        s->rx_on / 240.0, s->decode / 240.0, s->prepare / 240.0);
    for (int k = 0; k < 4; k++)
        if (s->margin[k] != INT32_MAX) say("MARGIN %c %.1f us\n", "ABCS"[k], s->margin[k] / 240.0);
    say("PLACES %" PRIu32 " %" PRIu32 " %" PRIu32 " %" PRIu32 " unheard %" PRIu32 "\n", s->by_place[0], s->by_place[1], s->by_place[2], s->by_place[3], s->unheard);
    say("HEARD found %" PRIu32 " intact %" PRIu32 " fixed %" PRIu32 " kept %" PRIu32 "\n", s->found, s->intact, s->fixed,
        s->frames);
    for (uint32_t k = 0; k < s->frames; k++) {
        const heard_t *const h = &host_frames[k];
        say("F %" PRIu32 " state %u kind %u opening %x type %02x wrong %u fixed %u late_us %.2f offset_hz %d level %u ", h->slot, h->state,
            h->frame.kind, h->frame.opening, h->frame.type, h->frame.wrong, h->frame.fixed, h->late / 16.0, 16 * h->offset, h->level);
        hex(h->frame.raw, sizeof h->frame.raw);
        say("\n");
        feed();
    }
    if (s->found) {                            /* per slot: link state, 16: heard, 32: intact */
        const uint32_t n = s->slots < HOST_SLOTS ? s->slots : HOST_SLOTS;
        for (uint32_t k = 0; k < n; k += 40u) {
            say("S %" PRIu32 " ", k);
            hex(host_slots + k, n - k < 40u ? n - k : 40u);
            say("\n");
            feed();
        }
    }
}

static bool parse_offer(const char *text)
{
    unsigned v[3];
    char x;
    if (strlen(text) != 6 || sscanf(text, "%2x%2x%2x%c", &v[0], &v[1], &v[2], &x) != 3) return false;
    for (unsigned k = 0; k < 3; k++) link_offer[k] = (uint8_t)v[k];
    return true;
}

/* A line from the PC during a live run. Every line, also an empty one, shows that the PC is still there. */
static void request(const char *line)
{
    unsigned a, b, p;
    int trim;
    char x;
    if (sscanf(line, "AMP %u %c", &a, &x) == 1 && a <= RADIO_AMPLITUDE_MAX) {
        tx.amplitude = (int)a;
        modem_tx_init(&tx);
    } else if (sscanf(line, "V %u %u %c", &a, &b, &x) == 2 && a <= 255 && b <= 255) host_motors(0, (uint8_t)a, (uint8_t)b);
    else if (sscanf(line, "V%u %u %u %c", &p, &a, &b, &x) == 3 && p >= 1 && p <= PLACES && a <= 255 && b <= 255) host_motors(p - 1u, (uint8_t)a, (uint8_t)b);
    else if (!strncmp(line, "OFFER ", 6)) parse_offer(line + 6);
    else if (sscanf(line, "TRIM %d %c", &trim, &x) == 1 && trim >= -200 && trim <= 200) {
        tuner.trim = trim;
        tuner.fixed = true;
    } else if (!strcmp(line, "AUTO")) tuner_start(&tuner, store.trim, store.learned);
    else if (!strcmp(line, "PAIR")) host_pair();
    else if (!strcmp(line, "OFF")) for (p = 0; p < PLACES; p++) host_off(p);
    else if (sscanf(line, "OFF%u %c", &p, &x) == 1 && p >= 1 && p <= PLACES) host_off(p - 1u);
    else if (!strcmp(line, "STOP")) host_stop();
}

static bool keep(void)
{
    store.learned = tuner.learned;
    store.trim = (int8_t)tuner.home;
    const bool good = store_save(&store);
    say("K paired %u trim %d %s\n", store.pairs, store.trim, good ? "kept" : "NOT KEPT");
    return good;
}

/* Called often. Tunes to the controller, and searches for one. */
static bool tune(link_state_t state)
{
    static uint32_t count, sum;
    static int64_t next;
    static link_state_t was;
    bool news = false;
    const int64_t t = esp_timer_get_time();
    if (state != LINK_CONNECTED || was != LINK_CONNECTED) {
        if (state == LINK_CONNECTED) tuner_connected(&tuner);
        count = host_stats.offsets;
        sum = host_stats.offset_sum;
        if (state == LINK_CONNECTED || state == LINK_JOINING || state == LINK_ANSWER || state == LINK_ACCEPTED) next = t + 1000000;
        else if (t >= next) {
            next = t + 1000000;
            tuner_search(&tuner);
        }
    } else if (host_stats.offsets - count >= TUNER_PACKETS) {
        const uint32_t n = host_stats.offsets, s = host_stats.offset_sum;
        const int hz = (int)((int64_t)(int32_t)(s - sum) * 16 / (int32_t)(n - count));
        const int before = tuner.trim;
        news = tuner_measure(&tuner, hz);
        if (news || tuner.trim != before) say("O offset_hz %d trim %d next %d\n", hz, before, tuner.trim);
        count = n;
        sum = s;
    }
    was = state;
    radio_trim(tuner.trim);
    return news;
}

/* Reports while the job runs: R slot report, C slot state chatpad, L slot state identifier, and T five times a second. Those of controllers 2 to 4
 * begin with R2, L2 and so on. */
static void watch(void)
{
    static char line[32];
    size_t n = 0;
    uint32_t seen = 0, total = 0;              /* offsets already reported */
    int64_t spoke = esp_timer_get_time(), told = spoke, fed = 0, connected = 0;
    bool news = false, fresh = false;          /* something to keep, and it is a new controller */
    int64_t saved = -1000000ll * LED_SAVED_MS; /* when a new controller was kept */
    while (host_busy()) {
        uint8_t b;
        int wait = 1;                          /* ms, for the first byte only */
        while (uart_read_bytes(PORT, &b, 1, pdMS_TO_TICKS(wait)) > 0) {
            wait = 0;
            if (b == '\r') continue;
            if (b != '\n') {
                if (n < sizeof line - 1u) line[n++] = (char)b;
                continue;
            }
            line[n] = 0;
            n = 0;
            spoke = esp_timer_get_time();
            request(line);
        }
        const int64_t t = esp_timer_get_time();
        live_event_t e;
        for (int k = 0; k < 16 && host_event(&e); k++) {
            char who[2] = {e.place ? (char)('1' + e.place) : 0, 0};
            say("%c%s %" PRIu32 " %u ", "LRIC"[e.kind], who, e.slot, e.state);
            hex(e.body, e.kind == EVENT_REPORT ? 12u : e.kind == EVENT_ITEM ? 2u : e.kind == EVENT_CHATPAD ? CHATPAD_BYTES : 8u);
            if (e.kind == EVENT_LINK) say(" %u", e.body[8]);
            say("\n");
            if (e.kind != EVENT_LINK) continue;
            if (e.state != LINK_CONNECTED) continue;
            connected = t;
            bool there = false;
            for (unsigned q = 0; q < store.pairs; q++) there |= !memcmp(store.paired[q], e.body, 8);
            if (!there) {
                store.pairs = (uint8_t)link_remember(store.paired, store.pairs, e.body);
                news = fresh = true;
            }
        }
        news |= tune(host_stats.state);
        if (news && connected && t - connected > 1500000) {      /* not in the middle of connecting */
            news = false;
            if (keep() && fresh) saved = esp_timer_get_time();
            fresh = false;
        }
        show_light(host_stats.pairing ? LED_PAIRING : host_stats.state != LINK_CONNECTED ? LED_WAITING :
                   t - saved < LED_SAVED_MS * 1000ll ? LED_SAVED : LED_CONNECTED);
        if (t - spoke > SILENT_MS * 1000ll) host_stop();
        if (t - told > 200000) {
            told = t;
            const uint32_t n = host_stats.offsets, s = host_stats.offset_sum;
            const int hz = n == seen ? 0 : (int)((int64_t)(int32_t)(s - total) * 16 / (int32_t)(n - seen));
            seen = n;
            total = s;
            say("T %" PRIu32 " state %d found %" PRIu32 " intact %" PRIu32 " fixed %" PRIu32 " late %" PRIu32 " trim %d offset %d light %u\n",
                host_stats.slots, host_stats.state, host_stats.found, host_stats.intact, host_stats.fixed,
                host_stats.late_samples, tuner.trim, hz, light);
        }
        if (t - fed > FEED_MS * 1000) {
            feed();
            fed = t;
        }
    }
    if (news) keep();
    show_light(LED_OFF);
}

/* Runs a job and waits for it. Any byte from the PC ends it early. */
static void run(job_t j)
{
    j.gain = gain;
    j.lead_us = lead_us;
    j.idle = modem_tx_idle();
    do j.word = console_step(now() & 0x7ffffu); while (!j.word);
    say("WORD %05" PRIx32 "\n", j.word);
    uart_wait_tx_done(PORT, pdMS_TO_TICKS(100));
    const int64_t limit = esp_timer_get_time() + (RUN_LIMIT_MS + 500) * 1000ll;
    uart_flush_input(PORT);
    host_run(&j);
    if (j.kind == JOB_HANG && j.crash) {       /* a crash of this core instead of the watchdog */
        vTaskDelay(pdMS_TO_TICKS(300));
        if (j.crash == 1) abort();
        *(volatile int *)0 = 0;
    }
    if (j.live) watch();
    int64_t fed = 0;
    while (host_busy()) {
        uint8_t b;
        if (uart_read_bytes(PORT, &b, 1, pdMS_TO_TICKS(20)) > 0) host_stop();
        const int64_t t = esp_timer_get_time();
        if (t > limit) radio_reset();
        if (t - fed > FEED_MS * 1000) {        /* a write to the watchdog holds up the bus of the other core */
            feed();
            fed = t;
        }
    }
    feed();
    show();
}

static bool parse_mine(const char *text)
{
    if (strlen(text) != 16) return false;
    for (unsigned k = 0; k < 8; k++) {
        unsigned v;
        int used = 0;
        if (sscanf(text + 2u * k, "%2x%n", &v, &used) != 1 || used != 2) return false;
        mine[k] = (uint8_t)v;
    }
    return true;
}

static bool command(const char *line)
{
    char text[20];
    int a, b;
    unsigned c;
    char x;
    if (!strcmp(line, "ID")) {
        say("%s radio %s connect %d\n", VERSION, radio_started() ? "on" : "off", HOST_CONNECT);
        say("PAIRED %u learned %d fixed %d light %u\n", store.pairs, tuner.learned, tuner.fixed, light);
        say("SET amplitude %d dc %d %d mirror %d trim %d gain %u lead %u named %d\n", tx.amplitude, tx.dc_i, tx.dc_q,
            tx.mirror, tuner.trim, gain, lead_us, named);
        return true;
    }
    if (!strcmp(line, "VECTOR") && !radio_started()) {
        const console_t demo = {.word = 0x2a5b7, .pairing = true, .sections = {{0x7f,0xc0}}};
        uint8_t bits[CONSOLE_A];
        for (unsigned b = 0; b < 2; b++) {
            unsigned n = console_packet(&demo, b != 0, bits);
            uint8_t packed[64] = {0};
            for (unsigned i = 0; i < n; i++) packed[i/8] |= bits[i] << (7-i%8);
            say("%u ", n);
            hex(packed, 32);
            hex(packed + 32, (n+7)/8 - 32);
            say("\n");
        }
        return true;
    }
    if (!strcmp(line, "START")) return radio_start();      /* its calibration emits tones */
    if (!strcmp(line, "RESET")) radio_reset();
    if (sscanf(line, "AMP %d %c", &a, &x) == 1 && a >= 0 && a <= RADIO_AMPLITUDE_MAX) tx.amplitude = a;
    else if (sscanf(line, "DC %d %d %c", &a, &b, &x) == 2 && a >= -20 && a <= 20 && b >= -20 && b <= 20) {
        tx.dc_i = a;
        tx.dc_q = b;
    } else if (sscanf(line, "MIRROR %d %c", &a, &x) == 1 && (a == 0 || a == 1)) tx.mirror = a;
    else if (sscanf(line, "TRIM %d %c", &a, &x) == 1 && a >= -200 && a <= 200) {
        radio_trim(tuner.trim = a);
        tuner.fixed = true;
    } else if (!strcmp(line, "AUTO")) {
        tuner_start(&tuner, store.trim, store.learned);
        radio_trim(tuner.trim);
    } else if (!strcmp(line, "FORGET")) {
        store = (store_t){.version = store.version};
        named = false;
        tuner_start(&tuner, 0, false);
        radio_trim(0);
        return store_save(&store);
    }
    else if (sscanf(line, "GAIN %u %c", &c, &x) == 1 && c >= 28 && c <= 72) gain = c;
    else if (sscanf(line, "LEAD %u %c", &c, &x) == 1 && c >= 5 && c <= 1500) lead_us = c;
    else if (sscanf(line, "MINE %17s %c", text, &x) == 1) {
        if (!HOST_CONNECT || !parse_mine(text)) return false;
        named = true;
        store.pairs = (uint8_t)link_remember(store.paired, store.pairs, mine);
        return store_save(&store);
    }
    else if (sscanf(line, "OFFER %17s %c", text, &x) == 1) return parse_offer(text);
    else if (!radio_started()) return false;
    else if (sscanf(line, "HOST %u %d %c", &c, &a, &x) == 2 && c >= SLOT_MS && c <= RUN_LIMIT_MS && a >= 0 && a <= 3 &&
             (a < 2 || named)) {               /* 0: pairing closed, 1: open, 2: open, and answer MINE, 3: closed, and answer MINE */
        job_t j = {.kind = JOB_HOST, .slots = c / SLOT_MS, .open = a == 1 || a == 2, .named = a >= 2};
        memcpy(j.mine, mine, sizeof j.mine);
        run(j);
        return true;
    } else if (((!strcmp(line, "LIVE") && (c = 0, true)) || (sscanf(line, "LIVE %u %c", &c, &x) == 1 && c >= 1 && c <= 86400)) &&
               HOST_CONNECT) {                 /* without a number: until the PC stops it or goes silent */
        job_t j = {.kind = JOB_HOST, .slots = c * 1000u / SLOT_MS, .live = true, .pairs = store.pairs};
        memcpy(j.paired, store.paired, sizeof j.paired);
        run(j);
        return true;
    } else if (sscanf(line, "ONE %d %u %c", &a, &c, &x) == 2 && a >= 2402 && a <= 2482 && c >= SLOT_MS &&
               c <= RUN_LIMIT_MS) {
        run((job_t){.kind = JOB_ONE, .mhz = a, .slots = c / SLOT_MS});
        return true;
    } else if (sscanf(line, "HANG %d %u %c", &a, &c, &x) == 2 && a >= 2402 && a <= 2482 && c <= 2) {
        run((job_t){.kind = JOB_HANG, .mhz = a, .crash = c, .level = (uint32_t)tx.amplitude});
        return true;
    } else return false;
    modem_tx_init(&tx);
    return true;
}

void app_main(void)
{
    const uart_config_t u = {.baud_rate = BAUD, .data_bits = UART_DATA_8_BITS, .parity = UART_PARITY_DISABLE,
                             .stop_bits = UART_STOP_BITS_1, .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
                             .source_clk = UART_SCLK_DEFAULT};
    /* Before the radio starts: afterwards the driver's set-up does not return. */
    uart_driver_install(PORT, 1024, 4096, 0, NULL, 0);
    uart_param_config(PORT, &u);
    uart_set_pin(PORT, 1, 3, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
    light_init();
    modem_tx_init(&tx);
    store_load(&store);
    tuner_start(&tuner, store.trim, store.learned);
    radio_trim(tuner.trim);
    host_init();
    static char line[256];
    size_t n = 0;
    for (;;) {
        uint8_t b;
        feed();
        if (uart_read_bytes(PORT, &b, 1, pdMS_TO_TICKS(100)) <= 0) continue;
        if (b == '\r') continue;
        if (b != '\n') {
            if (n < sizeof line) line[n++] = (char)b;
            continue;
        }
        if (n && n < sizeof line) {
            line[n] = 0;
            say(command(line) ? "OK\n" : "ERR\n");
        }
        n = 0;
    }
}
