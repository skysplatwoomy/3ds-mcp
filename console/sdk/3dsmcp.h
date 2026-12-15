// SPDX-License-Identifier: MIT
#pragma once
#include <stdbool.h>
#include <stdint.h>

// Optional, cooperative instrumentation. All paths are under the managed SD root.
// Use one instance per application on its main thread.
typedef struct {
    char root[96], session[17], last[17], breakpoint[33], location[33];
    uint64_t started, heartbeat, polled, expiry;
    uint32_t frames, frame_us, peak_us;
    int32_t watch;
    bool paused, step;
} M3SDK;

typedef int (*M3Test)(const char *test, void *context);

bool m3sdk_init(M3SDK *sdk, const char *app);
void m3sdk_log(M3SDK *sdk, const char *line);
// Call once per frame, including when paused. A false return suppresses only the
// simulation update. Keep APT, graphics, the physical exit key and polling alive.
bool m3sdk_poll(M3SDK *sdk, const char *location, M3Test test, void *context);
void m3sdk_frame(M3SDK *sdk, uint32_t work_us, int32_t watch);
void m3sdk_exit(M3SDK *sdk);
uint64_t m3sdk_now_us(void);
