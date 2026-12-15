// SPDX-License-Identifier: MIT
#ifndef __3DS__
#define _POSIX_C_SOURCE 200809L
#endif
#include "3dsmcp.h"
#ifdef __3DS__
#include <3ds.h>
#define BASE "sdmc:/3ds/3ds-mcp"
#else
#include <time.h>
#define BASE "."
#endif
#include <errno.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

uint64_t m3sdk_now_us(void) {
#ifdef __3DS__
    uint64_t ticks = svcGetSystemTick();
    return (ticks / SYSCLOCK_ARM11) * 1000000 + (ticks % SYSCLOCK_ARM11) * 1000000 / SYSCLOCK_ARM11;
#else
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return now.tv_sec * UINT64_C(1000000) + now.tv_nsec / 1000;
#endif
}

static bool identifier(const char *s) {
    return s && *s && strlen(s) <= 32 &&
           strspn(s, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") ==
               strlen(s);
}

static void path(char out[128], const M3SDK *s, const char *file) {
    snprintf(out, 128, "%s/%s", s->root, file);
}

static bool publish(const M3SDK *s, const char *name, const char *text) {
    char tmp[128], dest[128];
    path(tmp, s, ".m3sdk-tmp");
    path(dest, s, name);
    FILE *f = fopen(tmp, "wb");
    if (!f)
        return false;
    bool ok = fputs(text, f) >= 0;
    if (fclose(f) || !ok || rename(tmp, dest)) {
        unlink(tmp);
        return false;
    }
    return true;
}

static bool report(M3SDK *s, bool running) {
    char buf[512];
    s->heartbeat = m3sdk_now_us();
    snprintf(buf, sizeof buf,
             "{\"v\":1,\"session\":\"%s\",\"running\":%s,\"paused\":%s,"
             "\"uptime_ms\":%" PRIu64 ",\"frames\":%" PRIu32 ",\"work_us\":%" PRIu32
             ",\"peak_us\":%" PRIu32 ",\"watch\":%" PRId32
             ",\"location\":\"%s\",\"breakpoint\":\"%s\"}\n",
             s->session, running ? "true" : "false", s->paused ? "true" : "false",
             (s->heartbeat - s->started) / 1000, s->frames, s->frame_us, s->peak_us, s->watch,
             s->location, s->breakpoint);
    return publish(s, "state.json", buf);
}

bool m3sdk_init(M3SDK *s, const char *app) {
    if (!s || !identifier(app))
        return false;
    memset(s, 0, sizeof *s);
    if (mkdir(BASE "/dev", 0700) && errno != EEXIST)
        return false;
    snprintf(s->root, sizeof s->root, BASE "/dev/%s", app);
    if (mkdir(s->root, 0700) && errno != EEXIST)
        return false;
    s->started = m3sdk_now_us();
    snprintf(s->session, sizeof s->session, "%016" PRIx64, s->started);
    strcpy(s->location, "init");
    if (!report(s, true))
        return false;
    m3sdk_log(s, "session started");
    return true;
}

void m3sdk_log(M3SDK *s, const char *line) {
    char file[128], old[128];
    path(file, s, "log.txt");
    struct stat st;
    if (!stat(file, &st) && st.st_size >= 131072) {
        path(old, s, "previous.log");
        if (rename(file, old))
            return;
    }
    FILE *f = fopen(file, "ab");
    if (!f)
        return;
    fprintf(f, "[%" PRIu64 "] %.512s\n", (m3sdk_now_us() - s->started) / 1000, line);
    fclose(f);
}

static void process(M3SDK *s, M3Test test, void *context, uint64_t now) {
    char file[128], line[160];
    path(file, s, "request.txt");
    FILE *f = fopen(file, "rb");
    if (!f)
        return;
    bool ok = fgets(line, sizeof line, f) != NULL;
    fclose(f);
    char session[17], id[17], cmd[16], arg[33], extra;
    if (!ok || sscanf(line, "%16s %16s %15s %32s %c", session, id, cmd, arg, &extra) != 4 ||
        strcmp(session, s->session) || strlen(id) != 16 || strspn(id, "0123456789abcdef") != 16 ||
        !strcmp(id, s->last) || !identifier(arg))
        return;
    strcpy(s->last, id);
    int result = 0;
    if (!strcmp(cmd, "pause"))
        s->paused = true;
    else if (!strcmp(cmd, "resume"))
        s->paused = false;
    else if (!strcmp(cmd, "step") && s->paused)
        s->step = true;
    else if (!strcmp(cmd, "break"))
        strcpy(s->breakpoint, arg);
    else if (!strcmp(cmd, "clear"))
        s->breakpoint[0] = 0;
    else if (!strcmp(cmd, "test") && test)
        result = test(arg, context);
    else
        result = -1;
    if (s->paused)
        s->expiry = now + 15000000;
    report(s, true);
    char response[192];
    snprintf(response, sizeof response,
             "{\"v\":1,\"session\":\"%s\",\"id\":\"%s\",\"result\":%d,\"frame\":%" PRIu32
             ",\"paused\":%s}\n",
             session, id, result, s->frames, s->paused ? "true" : "false");
    publish(s, "reply.json", response);
    m3sdk_log(s, cmd);
}

bool m3sdk_poll(M3SDK *s, const char *location, M3Test test, void *context) {
    uint64_t now = m3sdk_now_us();
    if (identifier(location))
        strcpy(s->location, location);
    if (*s->breakpoint && !strcmp(s->location, s->breakpoint)) {
        s->breakpoint[0] = 0;
        s->paused = true;
        s->expiry = now + 15000000;
        report(s, true);
    }
    if (s->paused && now >= s->expiry) {
        s->paused = false;
        m3sdk_log(s, "pause timed out");
        report(s, true);
    }
    if (now - s->polled >= 100000) {
        s->polled = now;
        process(s, test, context, now);
    }
    if (now - s->heartbeat >= 1000000)
        report(s, true);
    if (s->step) {
        s->step = false;
        return true;
    }
    return !s->paused;
}

void m3sdk_frame(M3SDK *s, uint32_t work_us, int32_t watch) {
    s->frames++;
    s->frame_us = work_us;
    if (work_us > s->peak_us)
        s->peak_us = work_us;
    s->watch = watch;
    if (s->paused)
        report(s, true);
}

void m3sdk_exit(M3SDK *s) {
    m3sdk_log(s, "session ended");
    report(s, false);
}
