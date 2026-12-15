// SPDX-License-Identifier: GPL-3.0-or-later
#include <3ds.h>
#include <stdio.h>
#include <stdlib.h>
#include <malloc.h>
#include <unistd.h>
#include "install.h"
#include "payload.h"

static const char *const slots[] = {"Observer", "Player", "Developer", "Admin"};
static const char *const rights[] = {"Screens + system state", "Screens + input + game launch",
                                     "Input + files + homebrew deployment",
                                     "Full access incl. removal and power"};
static const char *const prompts[] = {"Install / enable the bundled service?",
                                      "Generate a NEW key? Old key stops working.",
                                      "Revoke this role's key?",
                                      "Disable remote access?",
                                      "Restore the last module, leaving LAN off?",
                                      "Remove service and keys? SD projects stay.",
                                      "Recover interrupted writes? LAN stays off.",
                                      "Reboot now? Save any work first.",
                                      "Enable installed module without update?"};
static PrintConsole top, bottom;
static char ip[20] = "Wi-Fi unavailable";
static const Release *selected;
static Runtime live;
static Outcome detection;
static bool romfs;
static int role = PLAYER;
static uint8_t unused_key[16];

static Outcome detect(void) {
    u8 model = 0;
    selected = NULL;
    if (R_FAILED(cfguInit()))
        return NOT_SUPPORTED;
    Result res = CFGU_GetSystemModel(&model);
    cfguExit();
    s64 version, commit, release, sd, format;
    if (R_FAILED(res) || svcGetSystemInfo(&version, 0x10000, 0) ||
        svcGetSystemInfo(&commit, 0x10000, 1) || svcGetSystemInfo(&format, 0x10000, 2) ||
        svcGetSystemInfo(&release, 0x10000, 0x200) || svcGetSystemInfo(&sd, 0x10000, 0x203))
        return NOT_SUPPORTED;
    // These pinned releases expose the UTF-16 launch path, 8 bytes per query.
    uint16_t path[16] = {0};
    for (size_t i = 0; i < sizeof path; i += 8) {
        s64 word;
        if (svcGetSystemInfo(&word, 0x10000, 0x400 + i))
            return WRONG_LAUNCH_PATH;
        memcpy((uint8_t *)path + i, &word, 8);
    }
    live = (Runtime){version,           commit, format, release, sd, model == CFG_MODEL_N3DSXL,
                     m3_root_boot(path)};
    if (!romfs)
        return INVALID_PAYLOAD;
    return m3_select(releases, sizeof releases / sizeof releases[0], live, &selected);
}

static void address(void) {
    u32 *buffer = memalign(0x1000, 0x100000);
    if (!buffer)
        return;
    if (R_SUCCEEDED(socInit(buffer, 0x100000))) {
        u32 addr = gethostid();
        const u8 *octet = (const u8 *)&addr;
        if (addr && addr != UINT32_MAX)
            snprintf(ip, sizeof ip, "%u.%u.%u.%u", octet[0], octet[1], octet[2], octet[3]);
        socExit();
    }
    free(buffer);
}

static Outcome key_action(bool revoke, bool only_if_empty) {
    Credentials keys = {0};
    if (m3_present(PEERS) && !m3_read(PEERS, &keys, sizeof keys)) {
        crypto_wipe(&keys, sizeof keys);
        return RECOVERY_REQUIRED;
    }
    if (only_if_empty && crypto_verify16(keys.key[role], unused_key)) {
        crypto_wipe(&keys, sizeof keys);
        return SUCCESS;
    }
    bool ok = revoke;
    if (revoke)
        memset(keys.key[role], 0, 16);
    else if (R_SUCCEEDED(psInit())) {
        ok = R_SUCCEEDED(PS_GenerateRandomBytes(keys.key[role], 16)) &&
             crypto_verify16(keys.key[role], unused_key);
        psExit();
    }
    if (ok)
        ok = m3_save(PEERS, &keys, sizeof keys);
    crypto_wipe(&keys, sizeof keys);
    return ok ? SUCCESS : IO_FAILURE;
}

static void draw(const char *note, int pending, bool reveal) {
    consoleSelect(&top);
    consoleClear();
    printf("\x1b[36m\n  3ds-mcp   /   " MANAGER_VERSION "         NEW 3DS XL\x1b[0m\n");
    printf("  --------------------------------------------\n");
    printf("  Luma %lu.%lu.%lu  %08lx  INI %lu.%lu\n", (unsigned long)(live.version >> 24),
           (unsigned long)(live.version >> 16 & 255), (unsigned long)(live.version >> 8 & 255),
           (unsigned long)live.commit, (unsigned long)(live.format >> 16),
           (unsigned long)(live.format & 65535));
    if (selected)
        printf("  Matched %s    %s\n\n", selected->label, ip);
    else
        printf("  %s\n\n", messages[detection]);
    printf("  Service on SD    %s\n", m3_owned()        ? "Managed module"
                                      : m3_present(MOD) ? "Unknown module"
                                                        : "Not installed");
    printf("  Access on exit   %s\n\n", m3_enabled() ? "Enabled after module boot" : "Disabled");
    printf("  \x1b[36m< %s >\x1b[0m\n  %s\n\n", slots[role], rights[role]);
    Credentials keys = {0};
    bool paired = m3_read(PEERS, &keys, sizeof keys) && crypto_verify16(keys.key[role], unused_key);
    if (paired && reveal) {
        printf("  Private pairing key. Do not share.\n\n  ");
        for (int i = 0; i < 16; i++)
            printf("%02X%s", keys.key[role][i], (i % 4 == 3) ? " " : "");
        printf("\n\n  Hide with B before leaving this screen.\n");
    } else
        printf("  %s\n", paired ? "Key saved. Press UP to reveal." : "This slot has no key.");
    crypto_wipe(&keys, sizeof keys);
    printf("\x1b[19;1H  Remote control pauses in the manager.\n");
    printf("  Hold L + R + START + SELECT on the device\n  to stop the service until reboot.\n");
    printf("\x1b[24;1H  \x1b[33mExperimental. Back up SD before use.\x1b[0m\n");
    printf("  If boot fails, power off and remove\n  /luma/sysmodules/rosalina.cxi from SD.\n");
    consoleSelect(&bottom);
    consoleClear();
    if (pending >= 0) {
        printf("\n  \x1b[33mConfirm on console\x1b[0m\n\n %s\n\n", prompts[pending]);
        if (pending == 0)
            printf("  Replaces managed Rosalina on SD.\n  Enables external modules in Luma.\n  "
                   "Reboot after install or update.\n\n  Replaces stock network input and\n  "
                   "debugger. No change to boot.firm.\n\n  Slot  %s\n",
                   slots[role]);
        printf("\n  A  Confirm       B  Cancel\n");
    } else {
        printf("\n  \x1b[36mService and pairing\x1b[0m\n\n");
        printf("  LEFT / RIGHT  Select role\n  A       Install / update / enable\n  UP      Show "
               "current key\n  Y       Create or rotate key\n  DOWN    Revoke this role\n  X       "
               "Disable LAN\n\n");
        printf("  \x1b[36mRecovery\x1b[0m\n\n  L       Roll back last update\n  L+A     Enable "
               "installed version\n  R       Recover interrupted writes\n  L+R+X   Uninstall "
               "service + keys\n\n");
        printf("  SELECT  Reboot      START  Exit\n\n");
        printf("  \x1b[33m%s\x1b[0m\n", note);
        printf("\x1b[24;1H  After setup, close this app.\n  On PC run 3ds-mcp pair --ip IP\n  "
               "Enter the key when prompted.\n");
    }
}

// APT calls these hooks before framebuffer transfer or entering sleep.
// Clear the key and cancel any pending approval before returning control.
static bool reset_menu;
static void on_apt(APT_HookType event, void *unused) {
    (void)unused;
    if (event == APTHOOK_ONSUSPEND || event == APTHOOK_ONSLEEP || event == APTHOOK_ONEXIT) {
        consoleSelect(&top);
        consoleClear();
        consoleSelect(&bottom);
        consoleClear();
        reset_menu = true;
    }
}

int main(void) {
    gfxInitDefault();
    consoleInit(GFX_TOP, &top);
    consoleInit(GFX_BOTTOM, &bottom);
    aptSetHomeAllowed(false);
    aptHookCookie cookie;
    aptHook(&cookie, on_apt, NULL);
    romfs = R_SUCCEEDED(romfsInit());
    detection = detect();
    address();
    int pending = -1;
    bool reveal = false;
    const char *note = selected ? "First run? Select a role, then A." : "Recovery only.";
    u64 hide = 0;
    draw(note, pending, reveal);
    while (aptMainLoop()) {
        gspWaitForVBlank();
        hidScanInput();
        u32 down = hidKeysDown(), held = hidKeysHeld();
        if (reset_menu) {
            reset_menu = false;
            pending = -1;
            reveal = false;
            note = "Resumed. Confirm actions again.";
        } else if (!down && !(reveal && osGetTime() >= hide))
            continue;
        else if (reveal) {
            reveal = false;
        } else if ((held & (KEY_L | KEY_R | KEY_X)) == (KEY_L | KEY_R | KEY_X))
            pending = 5;
        else if ((held & (KEY_L | KEY_A)) == (KEY_L | KEY_A))
            pending = 8;
        else if (pending >= 0) {
            if (down & KEY_B)
                pending = -1;
            else if (down & KEY_A) {
                Outcome result = SUCCESS;
                aptSetSleepAllowed(false);
                if ((pending == 0 || pending == 1 || pending == 4 || pending == 8) &&
                    (detection = detect()) != SUCCESS)
                    result = detection;
                else
                    switch (pending) {
                    case 0:
                        result = m3_prepare();
                        if (!result)
                            result = key_action(false, true);
                        if (!result)
                            result = m3_enable(selected);
                        break;
                    case 1:
                        result = m3_prepare();
                        if (!result)
                            result = key_action(false, false);
                        break;
                    case 2:
                        result = key_action(true, false);
                        break;
                    case 3:
                        result = m3_disable();
                        break;
                    case 4:
                        result = m3_rollback(selected);
                        break;
                    case 5:
                        result = m3_uninstall(true);
                        break;
                    case 6:
                        detect();
                        result = m3_recover(selected);
                        break;
                    case 7:
                        if (R_FAILED(APT_HardwareResetAsync()))
                            result = IO_FAILURE;
                        break;
                    case 8:
                        result = m3_resume(selected);
                        break;
                    }
                aptSetSleepAllowed(true);
                note = messages[result];
                if (!result && (pending == 0 || pending == 1)) {
                    note = pending == 0 ? "Installed. Note key, then reboot."
                                        : "Key changed. Close app to apply.";
                    reveal = true;
                } else if (!result && (pending == 4 || pending == 5))
                    note = "Reboot to finish. LAN disabled.";
                pending = -1;
            }
        } else if (down & KEY_START)
            break;
        else if (down & KEY_LEFT)
            role = (role + 3) % 4;
        else if (down & KEY_RIGHT)
            role = (role + 1) % 4;
        else if (down & KEY_UP)
            reveal = true;
        else if (down & KEY_A)
            pending = 0;
        else if (down & KEY_Y)
            pending = 1;
        else if (down & KEY_DOWN)
            pending = 2;
        else if (down & KEY_X)
            pending = 3;
        else if (down & KEY_L)
            pending = 4;
        else if (down & KEY_R)
            pending = 6;
        else if (down & KEY_SELECT)
            pending = 7;
        hide = osGetTime() + 60000;
        draw(note, pending, reveal);
    }
    consoleSelect(&top);
    consoleClear();
    aptUnhook(&cookie);
    if (romfs)
        romfsExit();
    gfxExit();
    return 0;
}
