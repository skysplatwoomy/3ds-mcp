// SPDX-License-Identifier: GPL-3.0-or-later
#include "saves.h"

// Canonical, ordered snapshot of one inactive application's user archive.
// Restore walks the live tree. Archive bytes never supply write destinations.
enum Mode { EXPORT, CHECK, MATCH, APPLY };
static struct {
    enum Mode mode;
    crypto_blake2b_ctx hash;
    File source;
    uint32_t offset, entries;
    uint8_t meta[M3_PATH + 8];
} snapshot;

static int emit(const void *data, uint32_t size, bool payload) {
    if (size > SAVE_LIMIT - snapshot.offset)
        return TOO_LARGE;
    if (!m3_alive())
        return CANCELLED;
    if (snapshot.mode >= MATCH) {
        int rc =
            disk_read(snapshot.source, snapshot.offset, payload ? m3_block : snapshot.meta, size);
        if (rc)
            return rc;
        if (!payload && memcmp(snapshot.meta, data, size))
            return UNSAFE;
    }
    crypto_blake2b_update(&snapshot.hash, data, size);
    snapshot.offset += size;
    return snapshot.mode == EXPORT && !m3_more(data, size) ? IO_ERROR : OK;
}

int save_entry(const char *name, bool directory, File file, uint64_t size) {
    if (!m3_path_valid(name, false) || size > SAVE_LIMIT || ++snapshot.entries > 1024)
        return UNSAFE;
    uint8_t entry[M3_PATH + 6];
    size_t n = strlen(name);
    entry[0] = directory ? 1 : 2;
    entry[1] = n;
    uint32_t length = directory ? 0 : size;
    memcpy(entry + 2, &length, 4);
    memcpy(entry + 6, name, n);
    int rc = emit(entry, n + 6, false);
    for (uint32_t pos = 0; !rc && pos < length;) {
        uint32_t chunk = length - pos > M3_DATA ? M3_DATA : length - pos;
        if (snapshot.mode < MATCH)
            rc = disk_read(file, pos, m3_block, chunk);
        if (!rc)
            rc = emit(m3_block, chunk, true);
        if (!rc && snapshot.mode == APPLY)
            rc = disk_write(file, pos, m3_block, chunk);
        pos += chunk;
    }
    return rc;
}

static int begin(uint64_t id, SaveHeader *h) {
    *h = (SaveHeader){.magic = {'M', '3', 'S', 'V'}, .version = 1, .id = id};
    return save_open(id, h);
}

int save_info(uint64_t id, SaveHeader *h) {
    int rc = begin(id, h);
    return rc ? rc : save_close(false);
}

static int walk(uint64_t id, enum Mode mode, const uint8_t *expected, uint32_t length,
                uint32_t incoming_size, bool updating) {
    SaveHeader h;
    int rc = begin(id, &h);
    if (rc)
        return rc;
    bool present = h.flags & SAVE_PRESENT;
    if (mode != EXPORT && (h.flags & (SAVE_SECURE | SAVE_UNCERTAIN)))
        rc = UNSAFE;
    if (!present && mode >= MATCH)
        rc = UNSAFE;
    if (mode == CHECK && present && (!expected || !crypto_verify32(expected, m3_zero)))
        rc = UNSAFE;
    if (mode == CHECK && !present && expected && crypto_verify32(expected, m3_zero))
        rc = CONFLICT;
    if (mode == CHECK && present && updating && (!incoming_size || incoming_size != h.capacity))
        rc = UNSAFE;
    snapshot.mode = mode;
    snapshot.offset = snapshot.entries = 0;
    crypto_blake2b_init(&snapshot.hash, 32);
    if (!rc)
        rc = emit(&h, sizeof h, false);
    if (!rc && present)
        rc = save_each(mode == APPLY);
    if (!rc)
        rc = emit(m3_zero, 1, false);
    uint8_t hash[32];
    crypto_blake2b_final(&snapshot.hash, hash);
    if (!rc && mode >= MATCH && length != snapshot.offset)
        rc = INTEGRITY;
    if (!rc && mode != EXPORT && present && crypto_verify32(expected, hash))
        rc = CONFLICT;
    if (!rc && mode == EXPORT && !m3_more(hash, 32))
        rc = IO_ERROR;
    int end = save_close(!rc && mode == APPLY);
    return rc ? rc : end;
}

int save_check(uint64_t id, const uint8_t *expected, uint32_t incoming_size, bool updating) {
    return walk(id, CHECK, expected, 0, incoming_size, updating);
}

int save_command(uint8_t op, uint8_t *p, size_t n) {
    if (n < 8)
        return INVALID;
    uint64_t id = get64(p);
    if (!m3_sd_app(id))
        return UNSAFE;
    Title info;
    int rc = title_info(id, &info);
    if (rc)
        return rc;
    Status status = {0};
    if (platform_status(&status) || status.title == id)
        return BUSY;
    if (op == SAVE_EXPORT)
        return n == 8 ? walk(id, EXPORT, NULL, 0, 0, false) : INVALID;
    if (op != SAVE_RESTORE || n != 78 || memcmp(p + 74, "YES!", 4))
        return INVALID;
    if (info.version != (p[8] | (p[9] << 8)))
        return BAD_VERSION;
    uint64_t size;
    rc = m3_restore_open(&snapshot.source, &size);
    if (rc)
        return rc;
    if (size > SAVE_LIMIT)
        rc = TOO_LARGE;
    // Preflight the entire archive against the current path set and file lengths.
    if (!rc)
        rc = walk(id, MATCH, p + 42, size, 0, false);
    if (!rc)
        rc = save_check(id, p + 10, 0, false);
    if (!rc && (platform_status(&status) || status.title == id))
        rc = BUSY;
    if (!rc)
        rc = walk(id, APPLY, p + 42, size, 0, false);
    disk_close(snapshot.source);
    if (!rc && save_check(id, p + 42, 0, false))
        return INTEGRITY;
    return rc;
}
