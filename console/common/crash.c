// SPDX-License-Identifier: GPL-3.0-or-later
#include "saves.h"

bool dump_name(const char *s) {
    if (strlen(s) != 23 || memcmp(s, "crash_dump_", 11) || strcmp(s + 19, ".dmp"))
        return false;
    for (int i = 11; i < 19; i++)
        if (s[i] < '0' || s[i] > '9')
            return false;
    return true;
}

// Luma v13.x ARM11 dump v1.3, with a user process and an exact expected title.
// Never export privileged processes, unlabelled memory or manager credentials.
int dump_read(File f, uint64_t size, uint64_t id) {
    uint8_t h[40], app[16];
    if (!m3_sd_app(id) || size < 148 || size > 40 + 92 + 96 + 4096 + 16 || disk_read(f, 0, h, 40) ||
        get64(h) != UINT64_C(0xdeadcafedeadc0de) || get32(h + 8) != 0x10003 ||
        get32(h + 12) % 65536 != 11 || get32(h + 16) > 3 || get32(h + 20) != size ||
        get32(h + 24) != 92 || get32(h + 28) > 96 || get32(h + 32) > 4096 ||
        148 + get32(h + 28) + get32(h + 32) != size || get32(h + 36) != 16 ||
        disk_read(f, size - 16, app, 16) || get64(app + 8) != id)
        return UNSAFE;
    return m3_stream_file(f, 0, size, NULL);
}
