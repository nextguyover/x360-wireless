/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * Plays the console. Microseconds from the start of packet A:
 *   0 send A (383)   2736 send B (359)   3561 listen for the controller (256)   8000 next A
 * The controller sends on the channel of the next A.
 * All times come from the cycle counter, as distances from one start, so errors do not add up. */
#include "host.h"

#include <string.h>

#include "esp_attr.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "modem.h"
#include "radio.h"

#define US(x)          ((uint32_t)(x) * CYCLES_PER_US)
#define SLOT           US(SLOT_MS * 1000u)
#define START_B        US(2736)
#define START_C        US(3561)
#define BURST_A        (CONSOLE_A + CONSOLE_AROUND)
#define BURST_B        (CONSOLE_B + CONSOLE_AROUND)
#define AROUND_US      40u                     /* a capture begins and ends this long beside the packet */
#define LISTEN_WORDS   ((256u + 2u * AROUND_US) * 16u)
#define SYNC_DELAY     12                      /* words between the start of a packet and the place modem_rx reports */

host_stats_t host_stats;
uint8_t host_slots[HOST_SLOTS];
heard_t host_frames[HOST_FRAMES];
volatile uint32_t host_beat;

static job_t job;
static volatile bool busy, stop;
static TaskHandle_t handle;
static StaticTask_t control;
static StackType_t stack[6144] __attribute__((aligned(16)));
static uint8_t bits[MODEM_MAX_BITS];
static console_t console;
static link_t link;
static uint32_t *const words_a = RADIO_WORDS, *const words_b = RADIO_WORDS + MODEM_TX_WORDS(BURST_A);
_Static_assert(MODEM_TX_WORDS(BURST_A) + MODEM_TX_WORDS(BURST_B) <= RADIO_BANK, "both packets fit");
_Static_assert(BURST_A <= MODEM_MAX_BITS, "a burst fits");
_Static_assert(LISTEN_WORDS <= RADIO_BANK, "a capture fits");

/* From core 1 to core 0. Each index is written by one side only. */
static live_event_t events[LIVE_EVENTS];
static volatile uint32_t written, taken;
/* From core 0 to core 1. */
static volatile uint32_t motors;               /* bit 16: new */
static volatile bool pair, off, share;
static uint32_t masked;                        /* interrupt state of core 1 before the job */

static void IRAM_ATTR publish(uint32_t slot, event_kind_t kind, const uint8_t *body, unsigned n)
{
    const uint32_t w = written;
    if (w - taken >= LIVE_EVENTS) return;
    live_event_t *const e = &events[w % LIVE_EVENTS];
    e->slot = slot;
    e->state = (uint8_t)link.state;
    e->kind = (uint8_t)kind;
    memcpy(e->body, body, n);
    __asm__ volatile("memw");
    written = w + 1u;
}

bool host_event(live_event_t *e)
{
    const uint32_t t = taken;
    if (t == written) return false;
    __asm__ volatile("memw");
    *e = events[t % LIVE_EVENTS];
    taken = t + 1u;
    return true;
}

void host_motors(uint8_t first, uint8_t second) { motors = 1u << 16 | (uint32_t)first << 8 | second; }
void host_pair(void) { pair = true; }
void host_off(void) { off = true; }
void host_share(bool on) { share = on; }

static void longest(uint32_t *most, uint32_t t0)
{
    const uint32_t t = now() - t0;
    if (t > *most) *most = t;
}

static void IRAM_ATTR tune(int mhz)
{
    const uint32_t t0 = now();
    radio_tune(mhz, 0);
    longest(&host_stats.tune, t0);
}

/* The oscillator has to be set already. The packet's first symbol begins at cycle due, the carrier before it earlier. */
static void IRAM_ATTR send(int kind, const uint32_t *words, unsigned n, uint32_t due)
{
    const uint32_t first = due - (MODEM_RAMP + CONSOLE_LEAD * MODEM_TX_SPS) * 30u;
    wait_until(first - US(job.lead_us));
    radio_tx_on(job.idle);
    const int32_t left = (int32_t)(first - now());
    if (left < host_stats.margin[kind]) host_stats.margin[kind] = left;
    if (left > 0) {
        const uint32_t worst = radio_play(words, MODEM_TX_WORDS(n), first, &host_stats.late_samples);
        if (worst > host_stats.worst_sample) host_stats.worst_sample = worst;
        host_stats.sent++;
    } else {
        host_stats.skipped++;
    }
    const uint32_t t0 = now();
    radio_tx_off();
    longest(&host_stats.tx_off, t0);
}

static void IRAM_ATTR prepare(void)
{
    const uint32_t t0 = now();
    modem_tx(bits, console_burst(&console, false, bits), words_a);
    modem_tx(bits, console_burst(&console, true, bits), words_b);
    longest(&host_stats.prepare, t0);
}

/* Listens on the channel of the next A. Returns the packet, or NULL. */
static const frame_t *IRAM_ATTR listen(uint32_t slot, unsigned channel, uint32_t due)
{
    static frame_t frame;
    /* The tuner sits 1 MHz beside the carrier, away from its own offset. */
    const int beside = channel ? 1 : -1;
    uint32_t t0 = now();
    radio_rx_on();
    longest(&host_stats.rx_on, t0);
    tune(CHANNEL_MHZ(channel) - beside);
    radio_gain(job.gain);
    const uint32_t begin = due - US(AROUND_US);
    const int32_t left = (int32_t)(begin - now());
    if (left < host_stats.margin[2]) host_stats.margin[2] = left;
    wait_until(begin);
    radio_capture_start(LISTEN_WORDS);
    if (!radio_capture_wait()) {
        host_stats.capture_failed = true;
        return NULL;
    }
    t0 = now();
    const int skip = (int)(CONTROLLER_FIRST * MODEM_RX_SPS);
    const modem_rx_t r = modem_rx(RADIO_CAPTURE, LISTEN_WORDS, beside, CONTROLLER_SYNC, CONTROLLER_BITS, skip,
                                  skip + (int)(2u * AROUND_US * 16u), bits);
    if (r.found) controller_read(bits, r.sync_errors, &frame);
    longest(&host_stats.decode, t0);
    if (!r.found) return NULL;
    host_stats.found++;
    host_stats.intact += frame.intact;
    host_stats.fixed += frame.fixed != 0;
    if (frame.intact && frame.kind != FRAME_OTHER) {
        host_stats.offset_sum += (uint32_t)(r.offset_hz / 16);
        host_stats.offsets++;
    }
    static unsigned fillers;
    if (!host_stats.frames) fillers = 0;
    const bool common = frame.kind == FRAME_FILLER && frame.intact;
    if (host_stats.frames < HOST_FRAMES && !(common && fillers >= 8u)) {
        fillers += common;
        host_frames[host_stats.frames++] = (heard_t){
            .slot = slot, .late = (int16_t)(r.start - skip - SYNC_DELAY - (int)AROUND_US * 16),
            .offset = (int16_t)(r.offset_hz / 16), .level = (uint16_t)r.level, .state = (uint8_t)link.state,
            .frame = frame};
    }
    return &frame;
}

/* The first calls take 100 us longer, until their code is in the cache. */
static void warm_up(void)
{
    radio_rx_on();
    radio_tune(2442, 0);
    radio_tx_off();
}

/* FreeRTOS would make up for every missed tick in one long interrupt. */
static inline void unmask(void)
{
    __asm__ volatile("wsr.ccompare0 %0; rsync" ::"a"(now() + US(1000)));
    portCLEAR_INTERRUPT_MASK_FROM_ISR(masked);
}

/* The flash can only be used while this core stands still in RAM, and the system arranges that with an interrupt. So let
 * interrupts in between a slot's work and the next A at cycle due. A write takes 0.2 ms and fits; an erase takes 9 ms
 * and costs a slot or two. Without room for five slots, lend it anyway: core 0 waits and cannot feed the watchdog. */
static void lend(uint32_t due)
{
    static unsigned starved;
    uint32_t end = due - US(job.lead_us + 600u);
    if ((int32_t)(end - now()) < (int32_t)US(300)) {
        if (++starved < 5u) return;
        end = now() + US(300);
    }
    starved = 0;
    unmask();
    wait_until(end);
    masked = portSET_INTERRUPT_MASK_FROM_ISR();
}

static void play_console(void)
{
    memset(&console, 0, sizeof console);
    console.word = job.word;
    if (job.live) link_live(&link, &console, (const uint8_t (*)[8])job.paired, job.pairs);
    else link_start(&link, &console, job.open, job.named ? job.mine : NULL);
    prepare();
    warm_up();
    uint32_t t = now() + US(10000);
    for (uint32_t slot = 0; (!job.slots || slot < job.slots) && !stop && link.end == END_NONE; slot++, t += SLOT) {
        const uint32_t next = console_step(console.word);
        tune(CHANNEL_MHZ(console_channel(console.word, false)));
        send(0, words_a, BURST_A, t);
        tune(CHANNEL_MHZ(console_channel(console.word, true)));
        send(1, words_b, BURST_B, t + START_B);
        const uint8_t state = (uint8_t)link.state;
        const frame_t *const f = listen(slot, console_channel(next, false), t + START_C);
        if (slot < HOST_SLOTS) host_slots[slot] = (uint8_t)(state | (f ? 16u : 0u) | (f && f->intact ? 32u : 0u));
        link_slot(&link, &console, f);
        if (job.live) {
            if (f && f->intact && f->kind == FRAME_REPORT) publish(slot, EVENT_REPORT, f->body, 12);
            if (f && f->intact && f->kind != FRAME_OTHER && f->raw[9] >> 4 != 15u) publish(slot, EVENT_ITEM, f->raw + 9, 2);
            if (pair) {
                pair = false;
                link_pair(&link, &console);
            }
            if (off) {
                off = false;
                link_off(&link);
            }
            const uint32_t m = motors;
            if (m >> 16) {
                motors = 0;
                link_motors(&link, (uint8_t)(m >> 8), (uint8_t)m);
            }
            if (state != link.state) {
                uint8_t body[9];
                memcpy(body, link.mine, 8);
                body[8] = state == LINK_CONNECTED ? (uint8_t)link.left : 0;
                publish(slot, EVENT_LINK, body, sizeof body);
            }
            host_stats.state = link.state;
        }
        console.word = next;
        console.slot++;
        prepare();
        if (share) lend(t + SLOT);
        host_stats.slots++;
        host_beat++;
    }
    host_stats.state = link.state;
    host_stats.end = link.end;
    host_stats.joins = link.joins;
}

/* Ordinary A packets of an idle console, all on one channel. */
static void one_channel(void)
{
    memset(&console, 0, sizeof console);
    console.word = job.word;
    link_start(&link, &console, false, NULL);
    warm_up();
    tune(job.mhz);
    uint32_t t = now() + US(10000);
    for (uint32_t slot = 0; slot < job.slots && !stop; slot++, t += SLOT) {
        console.slot = slot;
        prepare();
        send(0, words_a, BURST_A, t);
        console.word = console_step(console.word);
        host_stats.slots++;
        host_beat++;
    }
}

/* For the test of the watchdog: a carrier, and then nothing moves any more. */
static void hang(void)
{
    tune(job.mhz);
    radio_tx_on(job.level);                    /* a steady I */
    for (;;) {}
}

static void serve(void *arg)
{
    (void)arg;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, portMAX_DELAY);
        masked = portSET_INTERRUPT_MASK_FROM_ISR();
        switch (job.kind) {
        case JOB_HOST: play_console(); break;
        case JOB_ONE: one_channel(); break;
        case JOB_HANG: hang(); break;
        }
        radio_tx_off();
        radio_rx_on();
        unmask();
        busy = false;
    }
}

void host_init(void)
{
    handle = xTaskCreateStaticPinnedToCore(serve, "host", sizeof stack, NULL, 20, stack, &control, 1);
}

bool host_busy(void) { return busy; }
void host_stop(void) { stop = true; }

void host_run(const job_t *j)
{
    job = *j;
    written = taken = motors = 0;
    pair = off = false;
    memset(&host_stats, 0, sizeof host_stats);
    for (int k = 0; k < 3; k++) host_stats.margin[k] = INT32_MAX;
    stop = false;
    busy = true;
    xTaskNotifyGive(handle);
}
