// SPDX-License-Identifier: GPL-3.0-or-later
#include "m3_resident.h"
#include "m3_release.h"
#include "MyThread.h"
#include "draw.h"
#include "menu.h"
#include "minisoc.h"
#include "input_redirection.h"
#include "pmdbgext.h"
#include <arpa/inet.h>

const uint64_t platform_ops = M3_OPS(PING, INPUT) | M3_OPS(LIST, REMOVE) |
                              M3_OPS(TITLES, UNINSTALL) | M3_OPS(REBOOT, PACKED) | M3_BIT(PROGRESS);
const uint8_t platform_id = ROSALINA;
static MyThread worker;
static u8 CTR_ALIGN(8) stack[0x5000];
static volatile bool suspended, overlay, stopped;
static volatile u32 last_ip, last_error;
static bool hooked, home;
static u32 checked_at;

int m3_result(Result rc) {
    if (R_SUCCEEDED(rc))
        return OK;
    m3_native = rc;
    if (R_SUMMARY(rc) == RS_NOTFOUND || (u32)rc == 0xc92044fa)
        return MISSING;
    if (R_DESCRIPTION(rc) == RD_ALREADY_EXISTS || (u32)rc == 0xc82044be)
        return CONFLICT;
    return PLATFORM;
}

uint32_t platform_ms(void) {
    return svcGetSystemTick() / (SYSCLOCK_ARM11 / 1000);
}
bool platform_random(void *p, size_t n) {
    if (R_FAILED(psInit()))
        return false;
    Result res = PS_GenerateRandomBytes(p, n);
    psExit();
    return R_SUCCEEDED(res);
}

int m3_application(uint64_t *id, uint32_t *pid, uint8_t *media) {
    FS_ProgramInfo app = {0};
    u32 flags;
    Result res = PMDBG_GetCurrentAppInfo(&app, pid, &flags);
    if (R_FAILED(res) && R_SUMMARY(res) != RS_NOTFOUND)
        return m3_result(res);
    *id = R_SUCCEEDED(res) ? app.programId : 0;
    *media = R_SUCCEEDED(res) ? app.mediaType : 0;
    if (!*id)
        *pid = 0;
    return OK;
}

static bool allowed(void) {
    uint64_t id;
    uint32_t pid;
    uint8_t media;
    return !m3_application(&id, &pid, &media) && id != M3_MANAGER;
}

bool platform_ready(void) {
    // HID_PAD reads the physical register, independent of redirected hid:USER.
    u32 chord = KEY_L | KEY_R | KEY_START | KEY_SELECT;
    if ((HID_PAD & chord) == chord)
        stopped = true;
    if (suspended || overlay || stopped || preTerminationRequested || menuShouldExit)
        return false;
    u32 now = platform_ms();
    if (now - checked_at >= 40) {
        if (!allowed())
            return false;
        checked_at = now;
    }
    return true;
}

int platform_status(Status *s) {
    uint64_t id;
    uint32_t pid;
    int rc = m3_application(&id, &pid, &s->media);
    if (rc || id == M3_MANAGER)
        return BUSY;
    s->title = id;
    s->pid = pid;
    NS_APPID active = 0;
    if (R_SUCCEEDED(APT_GetAppletManInfo(APTPOS_NONE, NULL, NULL, NULL, &active)))
        s->applet = active;
    s->uptime_ms = platform_ms();
    s->kernel = osGetKernelVersion();
    s->flags = 1;
    s->model = CFG_MODEL_N3DSXL;
    if (R_SUCCEEDED(ptmuInit())) {
        u8 charging = 0;
        PTMU_GetBatteryLevel(&s->battery);
        PTMU_GetBatteryChargeState(&charging);
        if (charging)
            s->flags |= 2;
        ptmuExit();
    }
    return OK;
}

int platform_input(const Pad *pad) {
    if (!allowed() || !platform_ready())
        return BUSY;
    // Do not allow a remote chord to open the local administration menu.
    if (menuCombo && (pad->keys & menuCombo) == menuCombo)
        return UNSAFE;
    if (!hooked) {
        Result rc = InputRedirection_DoOrUndoPatches();
        if (R_FAILED(rc))
            return m3_result(rc);
        hooked = true;
    }
    u32 values[4];
    m3_pack_pad(pad, values);
    m3_redirect(values);
    bool next = (pad->keys & 0x4000) != 0;
    if (home != next) {
        Result r = srvPublishToSubscriber(next ? 0x204 : 0x205, 0);
        if (R_FAILED(r))
            return m3_result(r);
        home = next;
    }
    return OK;
}

void platform_release(void) {
    if (home) {
        srvPublishToSubscriber(0x205, 0);
        home = false;
    }
    if (!hooked)
        return;
    const u32 neutral[] = {0xfff, 0x02000000, 0x7ff7ff, 0x80800081};
    m3_redirect(neutral);
    Result rc = InputRedirection_DoOrUndoPatches();
    if (R_FAILED(rc)) {
        last_error = rc;
        stopped = true;
    } else
        hooked = false;
}

int net_poll(int fd, bool write, unsigned ms) {
    struct pollfd p = {.fd = fd, .events = write ? POLLOUT : POLLIN};
    int count = socPoll(&p, 1, ms);
    return count <= 0 ? count : (p.revents & p.events) ? 1 : -1;
}

int net_io(int fd, bool write, void *buf, unsigned len) {
    return write ? socSend(fd, buf, len, MSG_DONTWAIT) : socRecv(fd, buf, len, MSG_DONTWAIT);
}

static int listener(int type, u32 ip) {
    int fd = socSocket(AF_INET, type, 0);
    if (fd < 0)
        return -1;
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_port = htons(M3_PORT)};
    addr.sin_addr.s_addr = ip;
    int yes = 1;
    socSetsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof yes);
    if (socBind(fd, (struct sockaddr *)&addr, sizeof addr) ||
        (type == SOCK_STREAM && socListen(fd, 1))) {
        socClose(fd);
        return -1;
    }
    return fd;
}

static void discovery(int udp) {
    struct sockaddr_in from = {0};
    socklen_t len = sizeof from;
    u8 query[23];
    int n = socRecvfrom(udp, query, sizeof query, MSG_DONTWAIT, (struct sockaddr *)&from, &len);
    if (n == 22 && !memcmp(query, M3_PROBE, 6)) {
        memcpy(query, M3_ANSWER, 6);
        socSendto(udp, query, n, MSG_DONTWAIT, (struct sockaddr *)&from, len);
    }
}

static void listen_lan(const Credentials *keys) {
    u32 ip = socGethostid();
    if (!ip || ip == UINT32_MAX)
        return;
    int tcp = listener(SOCK_STREAM, ip);
    if (tcp < 0)
        return;
    int udp = listener(SOCK_DGRAM, INADDR_ANY);
    last_ip = ip;
    while (platform_ready() && (u32)socGethostid() == ip) {
        struct pollfd poll[2] = {{.fd = tcp, .events = POLLIN}, {.fd = udp, .events = POLLIN}};
        int n = socPoll(poll, udp < 0 ? 1 : 2, 150);
        if (n < 0 || (poll[0].revents & ~POLLIN))
            break;
        if (!n)
            continue;
        if (poll[1].revents & POLLIN)
            discovery(udp);
        if (poll[0].revents & POLLIN) {
            int fd = socAccept(tcp, NULL, NULL);
            if (fd < 0)
                break;
            if (platform_ready() && allowed())
                m3_serve(fd, keys);
            socClose(fd);
        }
    }

    if (udp >= 0)
        socClose(udp);
    socClose(tcp);
}

static bool compatible(void) {
    s64 version, commit, release, sd, format;
    return isN3DS && !svcGetSystemInfo(&version, 0x10000, 0) && version == M3_LUMA_VERSION &&
           !svcGetSystemInfo(&commit, 0x10000, 1) && (u32)commit == M3_LUMA_COMMIT &&
           !svcGetSystemInfo(&format, 0x10000, 2) && format == M3_LUMA_FORMAT &&
           !svcGetSystemInfo(&release, 0x10000, 0x200) && release &&
           !svcGetSystemInfo(&sd, 0x10000, 0x203) && sd;
}

static void run(void) {
    // Wait until the normal Rosalina menu has initialized HID and system applets.
    if (!compatible()) {
        stopped = true;
        return;
    }
    // Wake immediately on Rosalina's sticky shutdown event, even while offline.
    while (!stopped &&
           R_DESCRIPTION(svcWaitSynchronization(preTerminationEvent, 1000000000LL)) == RD_TIMEOUT) {
        if (!isHidInitialized || !platform_ready() || !allowed() || !isServiceUsable("soc:U") ||
            !isServiceUsable("ps:ps"))
            continue;
        Credentials keys = {0};
        if (m3_sd_open(&keys)) {
            Result rc = miniSocInit();
            if (R_SUCCEEDED(rc)) {
                listen_lan(&keys);
                miniSocExit();
            } else
                last_error = rc;
            m3_sd_close();
        }
        crypto_wipe(&keys, sizeof keys);
    }
}

void m3_start(void) {
    Result res = MyThread_Create(&worker, run, stack, sizeof stack, 0x30, CORE_SYSTEM);
    if (R_FAILED(res)) {
        stopped = true;
        last_error = res;
    }
}
void m3_suspend(bool sleeping) {
    suspended = sleeping;
}
void m3_overlay(bool visible) {
    overlay = visible;
}
void m3_stop(void) {
    if (!preTerminationRequested) {
        menuShouldExit = true;
        preTerminationRequested = true;
        svcSignalEvent(preTerminationEvent);
    }
    if (worker.handle)
        MyThread_Join(&worker, 300000000LL);
}
void m3_menu(void) {
    do {
        Draw_Lock();
        Draw_ClearFramebuffer();
        Draw_DrawString(10, 10, COLOR_TITLE, "3ds-mcp 0.1  /  Luma " M3_LUMA_LABEL);
        Draw_DrawString(10, 34, COLOR_WHITE,
                        stopped ? "Stopped for this boot."
                                : "Local menu open. Remote access paused.");
        Draw_DrawFormattedString(10, 56, COLOR_WHITE, "Last error  0x%08lx", last_error);
        Draw_DrawFormattedString(10, 73, COLOR_WHITE, "Last LAN IP  %u.%u.%u.%u",
                                 (unsigned)(last_ip & 255), (unsigned)(last_ip >> 8 & 255),
                                 (unsigned)(last_ip >> 16 & 255), (unsigned)(last_ip >> 24));
        Draw_DrawString(10, 95, COLOR_WHITE,
                        "A  Stop until reboot\nB  Back\n\nEmergency stop at any time\nL + R + "
                        "START + SELECT\n\nUse the CIA to manage keys or uninstall.");
        Draw_FlushFramebuffer();
        Draw_Unlock();
        u32 buttons = waitInputWithTimeout(500);
        if (buttons & KEY_A)
            stopped = true;
        if (buttons & KEY_B)
            break;
    } while (!menuShouldExit);
}

void platform_power(uint8_t op) {
    if (op == REBOOT)
        APT_HardwareResetAsync();
    else
        srvPublishToSubscriber(0x203, 0);
}
