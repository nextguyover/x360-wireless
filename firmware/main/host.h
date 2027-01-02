/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * Jobs of core 1. While one runs, that core has its interrupts masked and does nothing else. */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#include "link.h"

#define CHANNEL_MHZ(c)  (2402 + 2 * (int)(c))
#define RUN_LIMIT_MS    20000u                 /* no job transmits for longer, except a live one */
#define SLOT_MS         8u
#define HOST_SLOTS      (RUN_LIMIT_MS / SLOT_MS)
#define HOST_FRAMES     400u
#define LIVE_EVENTS     256u

typedef enum { JOB_HOST, JOB_ONE, JOB_HANG } job_kind_t;

typedef struct {
    job_kind_t kind;
    int mhz;                                   /* one channel, hang */
    uint32_t slots;
    uint32_t word;                             /* hop register to begin with, not 0 */
    bool open;                                 /* pairing */
    bool live;                                 /* goes on without the controller and reports as it hears */
    bool named;                                /* answer the controller mine */
    uint8_t mine[8];
    uint8_t pairs, paired[LINK_PAIRED][8];     /* live: the controllers that may connect */
    uint32_t lead_us;                          /* the chain goes on this long before a packet */
    unsigned gain;
    uint32_t idle;                             /* converter word for silence */
    uint32_t crash;                            /* hang: 0 loop, 1 abort, 2 bad access */
    uint32_t level;                            /* hang: height of the carrier */
} job_t;

typedef struct {
    uint32_t slot;
    int16_t late;                              /* arrival against the plan, 1/16 us */
    int16_t offset;                            /* of the carrier, 16 Hz */
    uint16_t level;
    uint8_t state;                             /* of the link before this packet */
    frame_t frame;
} heard_t;

typedef struct {
    uint32_t slots, sent, skipped, late_samples, worst_sample;       /* cycles */
    uint32_t tune, tx_off, rx_on, decode, prepare;                   /* longest, cycles */
    int32_t margin[4];                                               /* A, B, listening, the whole slot: smallest time left, cycles */
    uint32_t by_place[PLACES], unheard;        /* intact packets; windows that came too late */
    uint32_t found, intact, fixed, frames;                           /* frames: kept in host_frames */
    uint32_t joins;                            /* connection frames answered */
    uint32_t offsets, offset_sum;              /* packets measured, and the sum of their offsets in 16 Hz. Both wrap */
    bool capture_failed;
    link_state_t state;                        /* live: of the controller that has come furthest */
    bool pairing;                              /* live: pairing is open, or somebody is connecting */
    link_end_t end;
} host_stats_t;

/* What a live run reports. Each kind has its own body. */
typedef enum { EVENT_LINK, EVENT_REPORT, EVENT_ITEM, EVENT_CHATPAD } event_kind_t;   /* identifier and why it left; 12 bytes; number and value, 2 bytes; 5 bytes */
typedef struct {
    uint32_t slot;
    uint8_t place;
    uint8_t state;
    uint8_t kind;
    uint8_t body[12];
} live_event_t;

extern host_stats_t host_stats;
extern uint8_t host_slots[HOST_SLOTS];         /* per slot: link state, 16: heard, 32: intact */
extern heard_t host_frames[HOST_FRAMES];       /* everything heard except intact fillers, of which only the first 8 */
extern volatile uint32_t host_beat;            /* moves in every slot */

void host_init(void);
bool host_busy(void);
void host_run(const job_t *job);
bool host_event(live_event_t *e);              /* the next one, or false */
void host_motors(unsigned place, uint8_t first, uint8_t second);                   /* requests to a live run */
void host_pair(void);
void host_off(unsigned place);
void host_share(bool on);                      /* around any use of the flash, also reading: see lend() in host.c */
void host_stop(void);                          /* asks the job to end; it does within one slot */
