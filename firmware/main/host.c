/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * Plays the console. Microseconds from the start of packet A:
 *   0 send A (383)   2736 send B (359)   3561, 4483, 5405, 6328 listen for controllers 1 to 4 (256)   8000 next A
 * Controllers 1 and 2 send on the channel of the next A, 3 and 4 on that of the one after it.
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
#define BURST_A        (CONSOLE_A + CONSOLE_AROUND)
#define BURST_B        (CONSOLE_B + CONSOLE_AROUND)
#define AROUND_US      10u                     /* a capture begins and ends this long beside the packet. They keep time to 3 us */
#define LISTEN_WORDS   ((CONTROLLER_END + 2u) * MODEM_RX_SPS + 2u * AROUND_US * 16u)     /* 267 us */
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
static links_t links;
static const uint16_t place_us[PLACES] = {3561, 4483, 5405, 6328};    /* when each controller starts */
static uint32_t *const words_a = RADIO_WORDS, *const words_b = RADIO_WORDS + MODEM_TX_WORDS(BURST_A);
_Static_assert(MODEM_TX_WORDS(BURST_A) + MODEM_TX_WORDS(BURST_B) <= RADIO_BANK, "both packets fit");
_Static_assert(BURST_A <= MODEM_MAX_BITS, "a burst fits");
_Static_assert(LISTEN_WORDS <= RADIO_BANK && LISTEN_WORDS % 8u == 0, "a capture fits, and is copied by eights");

/* From core 1 to core 0. Each index is written by one side only. */
static live_event_t events[LIVE_EVENTS];
static volatile uint32_t written, taken;
/* From core 0 to core 1. */
static volatile uint32_t motors[PLACES];       /* bit 16: new */
static volatile bool pair, off[PLACES], share;
static uint32_t masked;                        /* interrupt state of core 1 before the job */

static void IRAM_ATTR publish(uint32_t slot, unsigned place, event_kind_t kind, const uint8_t *body, unsigned n)
{
    const uint32_t w = written;
    if (w - taken >= LIVE_EVENTS) return;
    live_event_t *const e = &events[w % LIVE_EVENTS];
    e->slot = slot;
    e->place = (uint8_t)place;
    e->state = (uint8_t)links.at[place].state;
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

void host_motors(unsigned place, uint8_t first, uint8_t second) { motors[place] = 1u << 16 | (uint32_t)first << 8 | second; }
void host_pair(void) { pair = true; }
void host_off(unsigned place) { off[place] = true; }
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

static void IRAM_ATTR prepare(bool second)
{
    const uint32_t t0 = now();
    modem_tx(bits, console_burst(&console, second, bits), second ? words_b : words_a);
    longest(&host_stats.prepare, t0);
}

/* Reads what was captured for one controller. Returns the packet, or NULL. */
static const frame_t *IRAM_ATTR decode(uint32_t slot, unsigned place, unsigned channel, const uint32_t *words)
{
    static frame_t frames[PLACES];
    frame_t *const f = &frames[place];
    const uint32_t t0 = now();
    const int skip = (int)(CONTROLLER_FIRST * MODEM_RX_SPS);
    const modem_rx_t r = modem_rx(words, LISTEN_WORDS, channel ? 1 : -1, CONTROLLER_SYNC, CONTROLLER_BITS, skip,
                                  skip + (int)(2u * AROUND_US * 16u), bits);
    if (r.found) controller_read(bits, r.sync_errors, f);
    longest(&host_stats.decode, t0);
    if (!r.found) return NULL;
    host_stats.found++;
    host_stats.intact += f->intact;
    host_stats.fixed += f->fixed != 0;
    host_stats.by_place[place] += f->intact;
    if (f->intact && f->kind != FRAME_OTHER) {
        host_stats.offset_sum += (uint32_t)(r.offset_hz / 16);
        host_stats.offsets++;
    }
    static unsigned fillers;
    if (!host_stats.frames) fillers = 0;
    const bool common = f->kind == FRAME_FILLER && f->intact;
    if (host_stats.frames < HOST_FRAMES && !(common && fillers >= 8u)) {
        fillers += common;
        host_frames[host_stats.frames++] = (heard_t){
            .slot = slot, .late = (int16_t)(r.start - skip - SYNC_DELAY - (int)AROUND_US * 16),
            .offset = (int16_t)(r.offset_hz / 16), .level = (uint16_t)r.level, .state = (uint8_t)links.at[place].state,
            .frame = *f};
    }
    return f;
}

/* Listens to all controllers of the slot that begins at cycle t. places: a bit for each. channels: of controllers 1 and 2, and of 3
 * and 4. Between two of them there is time to read a packet or to change the channel, not for both. So a packet is put
 * aside where that is needed, into the room of the packets that have been sent already, and read during the next capture. */
static void IRAM_ATTR listen(uint32_t slot, uint32_t t, unsigned places, const unsigned *channels, const frame_t **heard)
{
    int tuned = -1, aside = -1;
    for (unsigned k = 0; k < PLACES; k++) {
        if (!(places >> k & 1u)) continue;
        const unsigned channel = channels[k / 2u];
        if (tuned != (int)channel) {
            /* The tuner sits 1 MHz beside the carrier, away from its own offset. */
            tune(CHANNEL_MHZ(channel) - (channel ? 1 : -1));
            tuned = (int)channel;
        }
        radio_gain(job.gain);
        const uint32_t begin = t + US(place_us[k] - AROUND_US);
        const int32_t left = (int32_t)(begin - now());
        if (left < host_stats.margin[2]) host_stats.margin[2] = left;
        const bool late = left < 0;
        if (!late) {
            wait_until(begin);
            radio_capture_start(LISTEN_WORDS);
        } else host_stats.unheard++;
        if (aside >= 0) heard[aside] = decode(slot, (unsigned)aside, channels[aside / 2], RADIO_WORDS);
        aside = -1;
        if (late) continue;
        if (!radio_capture_wait()) {
            host_stats.capture_failed = true;
            continue;
        }
        if (places >> (k + 1u) && k) {         /* somebody follows, and it is not the same channel with time enough */
            const uint32_t *from = RADIO_CAPTURE;
            uint32_t *to = RADIO_WORDS;
            for (unsigned n = 0; n < LISTEN_WORDS / 8u; n++, from += 8, to += 8) {
                to[0] = from[0]; to[1] = from[1]; to[2] = from[2]; to[3] = from[3];
                to[4] = from[4]; to[5] = from[5]; to[6] = from[6]; to[7] = from[7];
            }
            aside = (int)k;
        } else heard[k] = decode(slot, k, channel, RADIO_CAPTURE);
    }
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
    if (job.live) links_live(&links, &console, (const uint8_t (*)[8])job.paired, job.pairs);
    else links_start(&links, &console, job.open, job.named ? job.mine : NULL);
    warm_up();
    prepare(true);
    prepare(false);
    uint32_t t = now() + US(10000);
    for (uint32_t slot = 0; (!job.slots || slot < job.slots) && !stop && links.at[0].end == END_NONE; slot++, t += SLOT) {
        const uint32_t next = console_step(console.word);
        const unsigned channels[2] = {console_channel(next, false), console_channel(console_step(next), false)};
        tune(CHANNEL_MHZ(console_channel(console.word, false)));
        send(0, words_a, BURST_A, t);
        prepare(true);
        if (share) lend(t + START_B);
        tune(CHANNEL_MHZ(console_channel(console.word, true)));
        send(1, words_b, BURST_B, t + START_B);
        const uint32_t t0 = now();
        radio_rx_on();
        longest(&host_stats.rx_on, t0);
        const unsigned places = links_listen(&links);
        const frame_t *heard[PLACES] = {NULL};
        uint8_t states[PLACES];
        for (unsigned k = 0; k < PLACES; k++) states[k] = (uint8_t)links.at[k].state;
        listen(slot, t, places, channels, heard);
        if (slot < HOST_SLOTS) host_slots[slot] = (uint8_t)(states[0] | (heard[0] ? 16u : 0u) | (heard[0] && heard[0]->intact ? 32u : 0u));
        links_slot(&links, &console, heard);
        if (job.live) {
            if (pair) {
                pair = false;
                links_pair(&links, &console);
            }
            unsigned most = LINK_CLOSED, busiest = LINK_CLOSED;
            for (unsigned k = 0; k < PLACES; k++) {
                link_t *const l = &links.at[k];
                const frame_t *const f = heard[k];
                if (f && f->intact && f->kind == FRAME_REPORT) publish(slot, k, EVENT_REPORT, f->body, 12);
                if (f && f->intact && f->kind == FRAME_CHATPAD) publish(slot, k, EVENT_CHATPAD, f->body + CHATPAD_FIRST, CHATPAD_BYTES);
                if (f && f->intact && f->kind != FRAME_OTHER && f->raw[9] >> 4 != 15u) publish(slot, k, EVENT_ITEM, f->raw + 9, 2);
                if (off[k]) {
                    off[k] = false;
                    link_off(l);
                }
                const uint32_t m = motors[k];
                if (m >> 16) {
                    motors[k] = 0;
                    link_motors(l, (uint8_t)(m >> 8), (uint8_t)m);
                }
                if (states[k] != l->state) {
                    uint8_t body[9];
                    memcpy(body, l->mine, 8);
                    body[8] = states[k] == LINK_CONNECTED ? (uint8_t)l->left : 0;
                    publish(slot, k, EVENT_LINK, body, sizeof body);
                }
                if (l->state > most) most = l->state;
                if (l->state != LINK_CONNECTED && l->state > busiest) busiest = l->state;
            }
            host_stats.state = (link_state_t)most;
            host_stats.pairing = busiest != LINK_CLOSED;
        }
        console.word = next;
        console.slot++;
        prepare(false);
        const int32_t rest = (int32_t)(t + SLOT - US(job.lead_us) - now());
        if (rest < host_stats.margin[3]) host_stats.margin[3] = rest;
        host_stats.slots++;
        host_beat++;
    }
    if (!job.live) host_stats.state = links.at[0].state;
    host_stats.end = links.at[0].end;
    for (unsigned k = 0; k < PLACES; k++) host_stats.joins += links.at[k].joins;
}

/* Ordinary A packets of an idle console, all on one channel. */
static void one_channel(void)
{
    memset(&console, 0, sizeof console);
    console.word = job.word;
    links_start(&links, &console, false, NULL);
    warm_up();
    tune(job.mhz);
    uint32_t t = now() + US(10000);
    for (uint32_t slot = 0; slot < job.slots && !stop; slot++, t += SLOT) {
        console.slot = slot;
        prepare(false);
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
    written = taken = 0;
    pair = false;
    for (unsigned k = 0; k < PLACES; k++) motors[k] = off[k] = 0;
    memset(&host_stats, 0, sizeof host_stats);
    for (int k = 0; k < 4; k++) host_stats.margin[k] = INT32_MAX;
    stop = false;
    busy = true;
    xTaskNotifyGive(handle);
}
