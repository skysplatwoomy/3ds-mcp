"""Minimal edits to clean, hash-pinned Rosalina source trees. Fail on changed anchors."""

# SPDX-License-Identifier: GPL-3.0-or-later
# Includes Luma3DS integration anchors, copyright Aurora Wright and TuxSH.
# See THIRD_PARTY.md for the applicable GPLv3 section 7 attribution and origin terms.
from pathlib import Path


def integrate(base: Path):
    def edit(path, changes):
        file = base / path
        s = file.read_text()
        for key, value in changes:
            if isinstance(key, tuple):
                i = s.index(key[0])
                j = s.index(key[1], i)
                s = s[:i] + value + s[j:]
            else:
                if s.count(key) != 1:
                    raise ValueError(
                        f"Unexpected {file.name} anchor {key!r}, matches={s.count(key)}"
                    )
                s = s.replace(key, value)
        marker = "#" if path == "Makefile" else "//"
        file.write_text(
            f"{marker} Modified by the 3ds-mcp project for its paired service, December 2026.\n" + s
        )

    edit(
        "Makefile",
        [
            ("source source/gdb source/menus", "source source/m3 source/menus"),
            ("source/gdb/xml data", "data"),
            ("include include/gdb include/menus", "include source/m3 include/menus"),
            ("CPPFILES\t:=", "CFILES := $(filter-out gdb.c debugger.c,$(CFILES))\nCPPFILES\t:="),
            (
                "draw.o: CFLAGS += -O3",
                "# Use the release build's -Os on overlay drawing as well.\n$(notdir $(patsubst %.c,%.o,$(wildcard $(TOPDIR)/source/m3/*.c))): CFLAGS += -Oz -fstack-usage -DBLAKE2_NO_UNROLLING",
            ),
        ],
    )
    edit(
        "source/main.c",
        [
            ('#include "menus/debugger.h"', '#include "m3_resident.h"'),
            (("    miniSocUnlockState(true);", "    // Kill the ac"), "    m3_stop();\n\n"),
            (("    // Termination request", "    Draw_Unlock();"), ""),
            ("    TaskRunner_Terminate();", "    m3_stop();\n    TaskRunner_Terminate();"),
            (
                (
                    "static void handleNextApplicationDebuggedByForce",
                    "static const ServiceManagerServiceEntry",
                ),
                "",
            ),
            (
                "    { 0x1000,                       handleNextApplicationDebuggedByForce    },\n",
                "",
            ),
            ("    bootdiagCreateThread();", "    bootdiagCreateThread();\n    m3_start();"),
            (
                "PTMSYSM_ReplyToSleepQuery(miniSocEnabled); // deny sleep request if we have network stuff running",
                "m3_suspend(true);\n            PTMSYSM_ReplyToSleepQuery(false);",
            ),
            (
                "case PTMNOTIFID_FULLY_AWAKE:\n            menuShouldExit",
                "case PTMNOTIFID_FULLY_AWAKE:\n            m3_suspend(false);\n            menuShouldExit",
            ),
            (
                "    Sleep__HandleNotification(notificationId);",
                "    m3_suspend(notificationId == 0x214);\n    Sleep__HandleNotification(notificationId);",
            ),
        ],
    )
    edit(
        "source/menus.c",
        [
            ('#include "menus/debugger.h"', '#include "m3_resident.h"'),
            ('"Rosalina menu",', '"Rosalina + 3ds-mcp",'),
            (
                '{ "Debugger options...", MENU, .menu = &debuggerMenu }',
                '{ "3ds-mcp status / disconnect", METHOD, .method = &m3_menu }',
            ),
        ],
    )
    edit(
        "source/menu.c",
        [
            ('#include "menu.h"', '#include "menu.h"\n#include "m3_resident.h"'),
            (
                "    if(!menuShouldExit && menuRefCount == 0)\n    {",
                "    if(!menuShouldExit && menuRefCount == 0)\n    {\n        m3_overlay(true);",
            ),
            (
                "            svcSleepThread(5 * 1000 * 100LL);\n        }\n        else\n            Draw_SetupFramebuffer();",
                "            svcSleepThread(5 * 1000 * 100LL);\n            m3_overlay(false);\n        }\n        else\n            Draw_SetupFramebuffer();",
            ),
            (
                "        Draw_FreeFramebufferCache();\n        svcKernelSetState(0x10000, 2 | 1);",
                "        Draw_FreeFramebufferCache();\n        svcKernelSetState(0x10000, 2 | 1);\n        m3_overlay(false);",
            ),
        ],
    )
    edit(
        "source/menus/miscellaneous.c",
        [
            ('#include "input_redirection.h"', '#include "m3_resident.h"'),
            (
                '"Start InputRedirection", METHOD, .method = &MiscellaneousMenu_InputRedirection',
                '"3ds-mcp status / disconnect", METHOD, .method = &m3_menu',
            ),
            (
                (
                    "void MiscellaneousMenu_InputRedirection(void)",
                    "void MiscellaneousMenu_UpdateTimeDateNtp(void)",
                ),
                "",
            ),
        ],
    )
    edit(
        "source/menus/process_list.c",
        [
            ('#include "gdb/server.h"', ""),
            ("extern GDBServer gdbServer;", ""),
            (
                ("    const char *checkbox;", "static void ProcessListMenu_DumpMemory"),
                """    return sprintf(out, "%-4lu    %-8.8s    %s", info->pid, info->name, info->isZombie ? "Zombie" : "");
    }

    """,
            ),
            (
                (
                    "static inline void ProcessListMenu_HandleSelected",
                    "s32 ProcessListMenu_FetchInfo",
                ),
                "",
            ),
            ("    nfds_t nfdsPrev;", ""),
            ("        nfdsPrev = gdbServer.super.nfds;", ""),
            (
                (
                    "        if(gdbServer.super.running)",
                    "        for(s32 i = 0; i < PROCESSES_PER_MENU_PAGE",
                ),
                "",
            ),
            ("pressed != 0 || nfdsPrev != gdbServer.super.nfds", "pressed != 0"),
            (
                "ProcessListMenu_HandleSelected(&infos[selected]);",
                "ProcessListMenu_MemoryViewer(&infos[selected]);",
            ),
        ],
    )
    edit(
        "source/input_redirection.c",
        [
            (
                ("bool inputRedirectionEnabled", "//                       local hid"),
                '#include "m3_resident.h"\n\n',
            ),
            (
                ("int inputRedirectionStartResult;", "void hidCodePatchFunc(void);"),
                """// Input buffers are only written by the authenticated service.
    void m3_redirect(const u32 words[4])
    {
        u32 *hid = PA_FROM_VA_PTR(hidData);
        u32 *ir = PA_FROM_VA_PTR(irData);
        memcpy(hid + 5, words, 12);
        *ir = words[3];
        __dmb();
    }

    """,
            ),
            (
                (
                    "Result InputRedirection_Disable(s64 timeout)",
                    "Result InputRedirection_DoOrUndoPatches(void)",
                ),
                "",
            ),
        ],
    )
    edit(
        "source/minisoc.c",
        [
            (
                "    miniSocLockState();",
                "    // Allow system network changes and rebind after wake.",
            ),
            (
                "    if(ret == 0)\n    {\n        miniSocUnlockState(false);\n\n        miniSocEnabled = false;\n        svcKernelSetState(0x10000, 0x10);\n    }",
                "    miniSocEnabled = false;",
            ),
            ("    svcKernelSetState(0x10000, 0x10);", ""),
        ],
    )
