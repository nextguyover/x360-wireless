/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover
 *
 * What the host says next, given what it heard. Portable C, no hardware. The exchange: README.md, "Pairing and connecting".
 *
 * Answering a controller is built in only with HOST_CONNECT=1. Without it, a run ends at the first request. */
#pragma once
#include "console.h"
#include "controller.h"

#ifndef HOST_CONNECT
#define HOST_CONNECT 0
#endif

#define LINK_PAIRED 8u                         /* controllers that are remembered */

typedef enum { LINK_CLOSED, LINK_OPEN, LINK_ANSWER, LINK_ACCEPTED, LINK_JOINING, LINK_CONNECTED } link_state_t;
typedef enum { END_NONE, END_REQUEST, END_GOODBYE, END_LOST } link_end_t;

typedef struct {
    link_state_t state;
    uint8_t place;                             /* 0 to 3: its section, its time, its light */
    link_end_t end;                            /* not END_NONE: stop sending */
    link_end_t left;                           /* in a run that stays: why the last controller went */
    bool connect;                              /* may answer paired controllers, and nobody else */
    bool stay;                                 /* a lost or leaving controller does not end the run */
    bool learn;                                /* while pairing is open, whoever asks is paired */
    bool confirmed;                            /* an ordinary packet has come since the welcome */
    bool off;                                  /* asked to switch the controller off */
    uint8_t mine[8];                           /* the present controller's own bytes */
    uint8_t motors[2], quiet;                  /* quiet: how often zeros are still sent */
    uint8_t chat, mods;                        /* chatpad: what is still to be said to it, and the keys Shift to People that are held */
    bool awake;                                /* it has been started */
    unsigned step, missed, joins;              /* joins: connection frames answered */
    uint8_t pairs, paired[LINK_PAIRED][8];     /* the oldest first */
} link_t;

extern uint8_t link_offer[3];                  /* what the open-pairing message carries */

/* Sets the flags and the section of c for the first slot. */
void link_start(link_t *l, console_t *c, bool open, const uint8_t *mine);
/* The same for a run that goes on until it is stopped. Without paired controllers, one has to
 * pair first. */
void link_live(link_t *l, console_t *c, const uint8_t (*paired)[8], unsigned pairs);
/* Adds to a list of LINK_PAIRED, in place of the oldest if it is full. Returns the new length. */
unsigned link_remember(uint8_t (*paired)[8], unsigned pairs, const uint8_t *who);
/* After a slot: f is what was heard in it, or NULL. Sets the flags and the section of c for the next one. */
void link_slot(link_t *l, console_t *c, const frame_t *f);
/* Between slots, in a live run. */
void link_pair(link_t *l, console_t *c);       /* opens pairing for 20 s, unless a controller is pairing or connected */
void link_motors(link_t *l, uint8_t first, uint8_t second);
void link_off(link_t *l);

/* Up to four controllers, each with a link of its own. */
typedef struct {
    unsigned places;                           /* 1 for a short run with one controller, PLACES for a live one */
    link_t at[PLACES];
} links_t;

void links_start(links_t *s, console_t *c, bool open, const uint8_t *mine);
void links_live(links_t *s, console_t *c, const uint8_t (*paired)[8], unsigned pairs);
unsigned links_listen(const links_t *s);       /* a bit for every place where somebody may send in this slot */
void links_slot(links_t *s, console_t *c, const frame_t *const heard[PLACES]);
void links_pair(links_t *s, console_t *c);     /* at the first free place */
