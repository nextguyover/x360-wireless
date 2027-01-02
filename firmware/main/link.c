/* SPDX-License-Identifier: GPL-3.0-or-later
 * Copyright (C) 2026 nextguyover */
#include "link.h"

#include <string.h>

#ifdef ESP_PLATFORM
#include "esp_attr.h"
#else
#define IRAM_ATTR
#endif

#define LOST_SLOTS 125u
#define DOUBTFUL   8u                         /* with more wrong symbols it may be noise */

#define LOST_AT_ONCE 8u                       /* a controller that never answered the welcome is given up sooner */
#define PAIRING_SLOTS 2500u                   /* 20 s, as long as the console's own window */
#define STUCK_SLOTS 1000u                     /* pairing began and the controller went silent */
#define ACCEPTED_SLOTS 25u                    /* the controller connects only after this message has ended (measured) */

/* The first byte is a code, as in the other messages. The other two are those of a real console. With made-up ones a
 * controller pairs, but its connections break after seconds. */
uint8_t link_offer[3] = {0x0d, 0xd3, 0x43};

/* The section of the link's place. The first two bytes name the message. */
static void IRAM_ATTR say(const link_t *l, console_t *c, uint8_t first, uint8_t second, const uint8_t *bytes, unsigned n)
{
    uint8_t *const to = c->sections[l->place];
    memset(to, 0, SECTION_BYTES);
    to[0] = first;
    to[1] = second;
    if (n) memcpy(to + 2, bytes, n);
}

#define HEARD           0x80u                  /* symbol 111, set in the first byte */
#define SAY_EMPTY       0x7f, 0xc0

static bool IRAM_ATTR paired(const uint8_t (*list)[8], unsigned pairs, const uint8_t *who)
{
    for (unsigned k = 0; k < pairs; k++)
        if (!memcmp(list[k], who, 8)) return true;
    return false;
}

unsigned IRAM_ATTR link_remember(uint8_t (*list)[8], unsigned pairs, const uint8_t *who)
{
    if (paired((const uint8_t (*)[8])list, pairs, who)) return pairs;
    if (pairs == LINK_PAIRED) memmove(list[0], list[1], --pairs * 8u);
    memcpy(list[pairs], who, 8);
    return pairs + 1u;
}

static void IRAM_ATTR idle(link_t *l, console_t *c, link_state_t state)
{
    l->state = state;
    l->step = l->missed = 0;
    l->confirmed = l->off = false;
    l->motors[0] = l->motors[1] = l->quiet = 0;
    l->chat = l->mods = 0;
    l->awake = false;
    c->pairing = state == LINK_OPEN;
    c->free = l->place;
    if (state == LINK_OPEN) say(l, c, 0x2f, 0xc0, link_offer, sizeof link_offer);
    else say(l, c, SAY_EMPTY, NULL, 0);
}

void link_start(link_t *l, console_t *c, bool open, const uint8_t *mine)
{
    memset(l, 0, sizeof *l);
    if (HOST_CONNECT && mine) {
        l->connect = true;
        memcpy(l->mine, mine, sizeof l->mine);
        l->pairs = (uint8_t)link_remember(l->paired, 0, mine);
    }
    idle(l, c, open ? LINK_OPEN : LINK_CLOSED);
}

void link_live(link_t *l, console_t *c, const uint8_t (*paired)[8], unsigned pairs)
{
    link_start(l, c, false, NULL);
    l->connect = l->stay = HOST_CONNECT;
    l->pairs = (uint8_t)(pairs < LINK_PAIRED ? pairs : LINK_PAIRED);
    memcpy(l->paired, paired, l->pairs * sizeof l->paired[0]);
}

void IRAM_ATTR link_pair(link_t *l, console_t *c)
{
    if (!l->connect || l->state > LINK_OPEN) return;           /* pairing or connected: do not disturb it */
    idle(l, c, LINK_OPEN);
    l->learn = true;
}

void IRAM_ATTR link_motors(link_t *l, uint8_t first, uint8_t second)
{
    l->motors[0] = first;
    l->motors[1] = second;
    l->quiet = 60;                             /* about a second of zeros after the end, in case one is lost */
}

void IRAM_ATTR link_off(link_t *l) { l->off = l->state == LINK_CONNECTED; }

static bool is(const frame_t *f, unsigned opening, unsigned type)
{
    return f && f->intact && f->kind == FRAME_OTHER && f->opening == opening && f->type == type;
}

#if HOST_CONNECT
/* The code, then the last four bytes of the identifier the controller has just sent. */
static void IRAM_ATTR address(const link_t *l, console_t *c, uint8_t first, uint8_t code, const uint8_t *mine)
{
    const uint8_t b[5] = {code, mine[4], mine[5], mine[6], mine[7]};
    say(l, c, first, 0xc0, b, sizeof b);
}

/* A controller has gone. */
static void IRAM_ATTR gone(link_t *l, console_t *c, link_end_t why)
{
    l->left = why;
    if (l->stay) idle(l, c, LINK_CLOSED);
    else l->end = why;
}

/* ---------- the chatpad ---------- */

/* It asks to be started (F0 03), and sends keys only after that. The order is that of a real console; what the second and the
 * third message ask for is not known. */
#define CHAT_WAKE   1u                         /* repeated until it answers F0 04 */
#define CHAT_SECOND 2u
#define CHAT_THIRD  4u
#define CHAT_MODS   8u                         /* the lights of Shift, green and orange */
#define CHAT_PEOPLE 16u

static void IRAM_ATTR chat_hear(link_t *l, const uint8_t *b)
{
    if (b[0] == 0xf0) {
        if (b[1] == 3u) {
            l->chat = CHAT_WAKE;
            l->awake = false;
        } else if (!l->awake) {
            l->chat = CHAT_SECOND | CHAT_THIRD | CHAT_MODS | CHAT_PEOPLE;
            l->awake = true;
        }
    } else if (b[0] == 0) {
        const uint8_t news = l->mods ^ b[1];
        if (news & 7u) l->chat |= CHAT_MODS;
        if (news & 8u) l->chat |= CHAT_PEOPLE;
        l->mods = b[1];
    }
}

/* The next message for it, or 0. */
static uint8_t IRAM_ATTR chat_next(link_t *l)
{
    if (l->step % 8u || !l->chat) return 0;
    if (l->chat & CHAT_WAKE) return l->step % 16u ? 0 : 0x1b;
    const uint8_t one = l->chat & (uint8_t)-l->chat;
    l->chat ^= one;
    return one == CHAT_SECOND ? 0x1d : one == CHAT_THIRD ? 0x18 : one == CHAT_MODS ? 0x10u | (l->mods & 7u) : l->mods & 8u ? 0x0b : 0x03;
}

static void IRAM_ATTR converse(link_t *l, console_t *c, const frame_t *f)
{
    if (l->learn && l->state == LINK_OPEN && is(f, 6, TYPE_REQUEST)) {
        memcpy(l->mine, f->body, sizeof l->mine);
        l->pairs = (uint8_t)link_remember(l->paired, l->pairs, l->mine);
    }
    /* Another controller than the one that is here has to take another place. */
    if (is(f, 15, TYPE_JOIN) && l->state != LINK_JOINING && l->state != LINK_CONNECTED &&
        paired((const uint8_t (*)[8])l->paired, l->pairs, f->body)) memcpy(l->mine, f->body, sizeof l->mine);
    const bool mine = l->pairs && f && f->intact && !memcmp(f->body, l->mine, sizeof l->mine);
    const uint8_t heard = f && f->intact ? HEARD : 0u;
    if (mine && is(f, 15, TYPE_GOODBYE)) {
        gone(l, c, END_GOODBYE);
        return;
    }
    if (mine && is(f, 15, TYPE_JOIN)) {        /* also from a controller that was paired before */
        idle(l, c, LINK_JOINING);
        l->learn = false;
        l->joins++;
        address(l, c, 0x6f, 0xbb, l->mine);       /* the welcome has to be in the very next slot */
        return;
    }
    l->step++;
    switch (l->state) {
    case LINK_OPEN:
        if (!mine || !is(f, 6, TYPE_REQUEST)) {
            if (l->stay && l->step >= PAIRING_SLOTS) idle(l, c, LINK_CLOSED);
            break;
        }
        l->state = LINK_ANSWER;
        l->step = 0;
        /* fall through */
    case LINK_ANSWER:
        if (mine && is(f, 6, TYPE_SECOND)) {
            l->state = LINK_ACCEPTED;
            l->step = 0;
            say(l, c, SAY_EMPTY, NULL, 0);
        } else if (l->stay && l->step >= STUCK_SLOTS) idle(l, c, LINK_OPEN);
        else address(l, c, 0x2f, 0xbc, l->mine);  /* until the controller goes on */
        break;
    case LINK_ACCEPTED:
        if (l->stay && l->step >= ACCEPTED_SLOTS) idle(l, c, LINK_CLOSED);
        else say(l, c, HEARD | 0x7f, 0xc0, NULL, 0);
        break;
    case LINK_JOINING:
        l->state = LINK_CONNECTED;
        /* fall through */
    case LINK_CONNECTED:
        l->missed = f && f->wrong <= DOUBTFUL ? 0 : l->missed + 1u;
        l->confirmed |= f && f->intact && f->kind != FRAME_OTHER;
        if (!l->confirmed && l->missed >= LOST_AT_ONCE) {
            idle(l, c, LINK_CLOSED);           /* it did not take the welcome. It will ask again */
            break;
        }
        if (l->missed >= LOST_SLOTS) {
            gone(l, c, END_LOST);
            break;
        }
        c->free = (uint8_t)(l->place + 1u);
        if (f && f->intact && f->kind == FRAME_CHATPAD) chat_hear(l, f->body + CHATPAD_FIRST);
        uint8_t chat;
        /* Times as after the real console's welcome. A cleared ACK bit makes the controller send its state again. */
        if (l->confirmed && l->step == 65u) say(l, c, heard | 0x08, (uint8_t)(0x42u + l->place), NULL, 0);     /* light of players 1 to 4 */
        else if (l->confirmed && l->step >= 84u && (l->step - 84u) % 125u == 0)            /* once a second */
            say(l, c, heard | 0x0c, (l->step - 84u) / 125u & 1u ? 0x1f : 0x1e, NULL, 0);
        else if (l->confirmed && l->off && l->step % 25u == 0) say(l, c, heard | 0x08, 0xc0, NULL, 0);
        else if (l->confirmed && l->step > 65u && (chat = chat_next(l))) say(l, c, heard | 0x0c, chat, NULL, 0);
        else if (l->confirmed && l->step > 65u && l->step % 2u && (l->motors[0] || l->motors[1] || l->quiet)) {
            const uint8_t b[3] = {0, l->motors[0], l->motors[1]};
            if (!l->motors[0] && !l->motors[1]) l->quiet--;
            say(l, c, heard | 0x1f, 0xc0, b, sizeof b);
        } else say(l, c, (l->step > 1u ? heard : 0u) | 0x0f, 0xc0, NULL, 0);   /* the first one is always without */
        break;
    default:
        break;
    }
}
#endif

void IRAM_ATTR link_slot(link_t *l, console_t *c, const frame_t *f)
{
#if HOST_CONNECT
    if (l->connect) {
        converse(l, c, f);
        return;
    }
#else
    (void)c;
#endif
    if (is(f, 6, TYPE_REQUEST)) l->end = END_REQUEST;
}

/* ---------- four at once ---------- */

/* The place a new controller takes: the one where pairing has begun, or else the first free one. PLACES if there is none. */
static unsigned IRAM_ATTR free_place(const links_t *s)
{
    for (unsigned k = 0; k < s->places; k++)
        if (s->at[k].state == LINK_ANSWER || s->at[k].state == LINK_ACCEPTED) return k;
    for (unsigned k = 0; k < s->places; k++)
        if (s->at[k].state < LINK_JOINING) return k;
    return PLACES;
}

/* What the header says about all of them together. */
static void IRAM_ATTR header(const links_t *s, console_t *c)
{
    c->pairing = false;
    for (unsigned k = 0; k < s->places; k++) c->pairing |= s->at[k].state == LINK_OPEN;
    c->free = (uint8_t)free_place(s);
}

void links_start(links_t *s, console_t *c, bool open, const uint8_t *mine)
{
    memset(s, 0, sizeof *s);
    s->places = 1;
    link_start(&s->at[0], c, open, mine);
}

void links_live(links_t *s, console_t *c, const uint8_t (*paired)[8], unsigned pairs)
{
    memset(s, 0, sizeof *s);
    s->places = PLACES;
    for (unsigned k = 0; k < PLACES; k++) {
        link_live(&s->at[k], c, paired, pairs);
        s->at[k].place = (uint8_t)k;
        say(&s->at[k], c, SAY_EMPTY, NULL, 0);
    }
    header(s, c);
}

unsigned IRAM_ATTR links_listen(const links_t *s)
{
    unsigned mask = 0;
    for (unsigned k = 0; k < s->places; k++)
        if (s->at[k].state > LINK_OPEN) mask |= 1u << k;
    const unsigned k = free_place(s);
    return k < PLACES ? mask | 1u << k : mask;
}

void IRAM_ATTR links_pair(links_t *s, console_t *c)
{
    const unsigned k = free_place(s);
    if (k < PLACES) link_pair(&s->at[k], c);
    header(s, c);
}

void IRAM_ATTR links_slot(links_t *s, console_t *c, const frame_t *const heard[PLACES])
{
    const unsigned listened = links_listen(s);
    for (unsigned k = 0; k < s->places; k++) {
        link_t *const l = &s->at[k];
        if (!(listened >> k & 1u)) continue;
        const unsigned joins = l->joins, pairs = l->pairs;
        link_slot(l, c, heard[k]);
        for (unsigned j = 0; j < s->places; j++) {
            link_t *const o = &s->at[j];
            if (j == k) continue;
            /* All know the same controllers. */
            if (l->pairs != pairs || l->state == LINK_ANSWER) {
                memcpy(o->paired, l->paired, sizeof o->paired);
                o->pairs = l->pairs;
            }
            /* It was switched off and on again before its old place was given up. */
            if (l->joins != joins && o->state >= LINK_JOINING && !memcmp(o->mine, l->mine, sizeof l->mine)) {
                o->left = END_LOST;
                idle(o, c, LINK_CLOSED);
            }
        }
    }
    /* The offer moves along when an earlier place becomes free. */
    const unsigned k = free_place(s);
    for (unsigned j = 0; j < s->places; j++) {
        link_t *const o = &s->at[j];
        if (o->state != LINK_OPEN || j == k) continue;
        const unsigned step = o->step;
        idle(o, c, LINK_CLOSED);
        o->learn = false;
        if (k < PLACES && s->at[k].state == LINK_CLOSED) {
            link_pair(&s->at[k], c);
            s->at[k].step = step;
        }
    }
    header(s, c);
}
