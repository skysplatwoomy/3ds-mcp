// SPDX-License-Identifier: MIT
#ifndef __3DS__
#define _POSIX_C_SOURCE 200809L
#include <time.h>
#include <signal.h>
static volatile sig_atomic_t done;
static void finish(int signal) {
    (void)signal;
    done = 1;
}
#else
#include <3ds.h>
#endif
#include "3dsmcp.h"
#include <stdio.h>
#include <string.h>

#ifdef __3DS__
#include "controller.h"
// Only the disposable archive demo CIA can create this marker. Never format or
// overwrite an archive, even when the previous run ended in a failed write.
static void marker(bool create) {
    s64 id;
    if (R_FAILED(svcGetProcessInfo(&id, CUR_PROCESS_HANDLE, 0x10001)) || id != 0x000400000e735a00LL)
        return;
    FS_Archive archive;
    Result r = FSUSER_OpenArchive(&archive, ARCHIVE_SAVEDATA, fsMakePath(PATH_EMPTY, ""));
    if (R_SUCCEEDED(r)) {
        const char expected[] = "3ds-mcp save marker v1";
        char found[sizeof expected];
        Handle f;
        u32 n = 0;
        FS_Path path = fsMakePath(PATH_ASCII, "/m3sample.dat");
        if (create) {
            r = FSUSER_CreateFile(archive, path, 0, sizeof expected);
            if (R_SUCCEEDED(r)) {
                r = FSUSER_OpenFile(&f, archive, path, FS_OPEN_WRITE, 0);
                if (R_SUCCEEDED(r)) {
                    r = FSFILE_Write(f, &n, 0, expected, sizeof expected, FS_WRITE_FLUSH);
                    if (R_FAILED(FSFILE_Close(f)) || n != sizeof expected)
                        r = -1;
                }
                if (R_SUCCEEDED(r))
                    r = FSUSER_ControlArchive(archive, ARCHIVE_ACTION_COMMIT_SAVE_DATA, NULL, 0,
                                              NULL, 0);
            }
        }
        r = FSUSER_OpenFile(&f, archive, path, FS_OPEN_READ, 0);
        if (R_SUCCEEDED(r)) {
            r = FSFILE_Read(f, &n, 0, found, sizeof found);
            FSFILE_Close(f);
            if (n != sizeof found || memcmp(found, expected, sizeof found))
                r = -1;
        }
        FSUSER_CloseArchive(archive);
    }
    printf("\x1b[11;3HSave marker   %-28s\n  Press X to create if absent.\n",
           R_SUCCEEDED(r) ? "verified" : "absent or unavailable");
}
#endif

static int run_test(const char *name, void *context) {
    const int *counter = context;
#ifdef __3DS__
    if (!strcmp(name, "pad_reset")) {
        memset(&probe, 0, sizeof probe);
        return 0;
    }
    if (!strcmp(name, "pad_check"))
        return PROBE_ALL ^ probe.seen;
#endif
    if (!strcmp(name, "counter"))
        return *counter >= 0 && *counter < 100000 ? 0 : 1;
    if (!strcmp(name, "intentional_failure"))
        return 1;
    return -1;
}

int main(void) {
    M3SDK sdk;
    int counter = 0;
#ifdef __3DS__
    gfxInitDefault();
    controller_init();
    printf("\x1b[36m\n  3ds-mcp     Instrumented example\x1b[0m\n\n  START closes this "
           "application.\n");
#else
    signal(SIGTERM, finish);
    signal(SIGINT, finish);
#endif
    if (!m3sdk_init(&sdk, "sample")) {
        puts("Managed SD directory unavailable.");
#ifdef __3DS__
        gfxExit();
#endif
        return 1;
    }
#ifdef __3DS__
    marker(false);
    while (aptMainLoop()) {
        gspWaitForVBlank();
        hidScanInput();
        if (hidKeysDown() & KEY_START)
            break;
        controller_read();
        if (hidKeysDown() & KEY_X)
            marker(true);
        if ((hidKeysDown() & KEY_A) && !(hidKeysHeld() & KEY_B))
            m3sdk_log(&sdk, "A pressed");
        printf("\x1b[7;3HFrame   %8lu    %s   \n  Counter %8d\n", (unsigned long)sdk.frames,
               sdk.paused ? "Paused" : "Running", counter);
#else
    while (!done) {
        nanosleep(&(struct timespec){.tv_nsec = 16000000}, NULL);
#endif
        if (m3sdk_poll(&sdk, "update", run_test, &counter)) {
            uint64_t start = m3sdk_now_us();
            counter = (counter + 1) % 100000;
            m3sdk_frame(&sdk, m3sdk_now_us() - start, counter);
        }
    }
    m3sdk_exit(&sdk);
#ifdef __3DS__
    gfxExit();
#endif
    return 0;
}
