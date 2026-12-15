// SPDX-License-Identifier: MIT
#pragma once
#include <3ds.h>

// Read the normal application-facing HID API, independent of the remote protocol.
// The result is a mask of observations still missing from the exercise.
enum {
    PROBE_AB = 1,
    PROBE_TRIGGERS = 2,
    PROBE_CIRCLE = 4,
    PROBE_STICK = 8,
    PROBE_TAP = 16,
    PROBE_DRAG = 32,
    PROBE_TEXT = 64,
    PROBE_ALL = 127
};
static struct {
    unsigned seen, length, drag;
    char text[9];
    bool touching;
} probe;

static PrintConsole top_screen, touch_screen;

static void controller_init(void) {
    consoleInit(GFX_BOTTOM, &touch_screen);
    printf("\x1b[36m\x1b[2;3HInput test\x1b[0m\x1b[5;4H[ TAP ]\x1b[9;4H[ START  -------->  "
           "--------> END ]"
           "\x1b[13;3HDrag across without lifting."
           "\x1b[16;3HType M3DS with four separate taps."
           "\x1b[20;2H+--------+--------+---------+--------+"
           "\x1b[22;2H|   M    |    3   |    D    |    S   |"
           "\x1b[24;2H+--------+--------+---------+--------+"
           "\x1b[28;3HY clears this exercise.");
    consoleInit(GFX_TOP, &top_screen);
}

static void controller_read(void) {
    u32 held = hidKeysHeld();
    circlePosition cp = {0}, cs = {0};
    touchPosition tp = {0};
    hidCircleRead(&cp);
    hidCstickRead(&cs);
    hidTouchRead(&tp);
    if (hidKeysDown() & KEY_Y)
        memset(&probe, 0, sizeof probe);
    if ((held & (KEY_A | KEY_B)) == (KEY_A | KEY_B))
        probe.seen |= PROBE_AB;
    if ((held & (KEY_ZL | KEY_ZR)) == (KEY_ZL | KEY_ZR))
        probe.seen |= PROBE_TRIGGERS;
    if (cp.dx > 35)
        probe.seen |= PROBE_CIRCLE;
    if (cs.dy > 20)
        probe.seen |= PROBE_STICK;

    bool touch = (held & KEY_TOUCH) != 0;
    if (!touch || tp.py < 50 || tp.py > 88)
        probe.drag = 0;
    else if (!probe.touching && tp.px < 72)
        probe.drag = 1;
    else if (probe.drag == 1 && tp.px >= 100 && tp.px < 220)
        probe.drag = 2;
    else if (probe.drag == 2 && tp.px >= 248)
        probe.seen |= PROBE_DRAG;
    if (touch && !probe.touching) {
        if (tp.px >= 16 && tp.px < 72 && tp.py >= 18 && tp.py <= 46)
            probe.seen |= PROBE_TAP;
        if (tp.py >= 144 && tp.py < 200 && tp.px < 320 && probe.length < 8) {
            probe.text[probe.length++] = "M3DS"[tp.px / 80];
            probe.text[probe.length] = 0;
        }
    }
    probe.touching = touch;
    if (!strcmp(probe.text, "M3DS"))
        probe.seen |= PROBE_TEXT;
    else
        probe.seen &= ~PROBE_TEXT;

    printf("\x1b[15;3HButtons     %08lx   Touch   %3u %3u   "
           "\x1b[17;3HCircle    %4d %4d   C-stick %4d %4d   "
           "\x1b[19;3HTyped       %-8s",
           (unsigned long)held, tp.px, tp.py, cp.dx, cp.dy, cs.dx, cs.dy, probe.text);
    printf("\x1b[21;3H[%c] A+B    [%c] ZL+ZR   [%c] Circle right"
           "\x1b[23;3H[%c] C up   [%c] Tap     [%c] Swipe   [%c] M3DS"
           "\x1b[26;3H%-27s",
           probe.seen & PROBE_AB ? 'x' : ' ', probe.seen & PROBE_TRIGGERS ? 'x' : ' ',
           probe.seen & PROBE_CIRCLE ? 'x' : ' ', probe.seen & PROBE_STICK ? 'x' : ' ',
           probe.seen & PROBE_TAP ? 'x' : ' ', probe.seen & PROBE_DRAG ? 'x' : ' ',
           probe.seen & PROBE_TEXT ? 'x' : ' ',
           probe.seen == PROBE_ALL ? "Input checks complete." : "Waiting for input.");
}
