// SPDX-License-Identifier: GPL-3.0-or-later
#include "saves.h"

bool m3_sd_app(uint64_t id) {
    return (id >> 32) == 0x40000 && (uint32_t)id && id != M3_MANAGER;
}
static bool dev_id(uint64_t id) {
    return (id & 0xffffffffffff00ffULL) == 0x000400000f730000ULL && id != M3_MANAGER;
}
void m3_hex(char *out, uint64_t id) {
    for (int i = 15; i >= 0; i--, id >>= 4)
        out[i] = "0123456789abcdef"[id & 15];
    out[16] = 0;
}

// A version- and size-bound note. An adoption is never permission to use
// the developer shortcut. General operations always require admin and consent.
enum { MANAGED = 1, ADOPTED = 2 };
static int note(Title *info, int action) {
    char path[28] = ".m3-note-";
    m3_hex(path + 9, info->title);
    File f;
    uint64_t size;
    Title stored = {0};
    int rc = disk_open(&f, path, false, &size);
    if (!rc) {
        rc = size == sizeof stored ? disk_read(f, 0, &stored, sizeof stored) : UNSAFE;
        disk_close(f);
        if (rc)
            return action ? rc : 0;
        if (!action) {
            uint8_t type = stored.flags;
            stored.flags = 0;
            return !memcmp(info, &stored, sizeof stored) ? type : 0;
        }
        rc = disk_delete(path);
    } else if (rc == MISSING)
        rc = OK;
    if (!action)
        return 0;
    if (action < 0 || rc)
        return rc;
    if ((rc = disk_open(&f, path, true, &size)))
        return rc;
    stored = *info;
    stored.flags = action;
    rc = disk_write(f, 0, &stored, sizeof stored);
    int closed = disk_close(f);
    return rc ? rc : closed;
}

static int detail(uint64_t id) {
    struct __attribute__((packed)) {
        Title title;
        char product[16];
        SaveHeader save;
    } d = {0};
    int rc = title_info(id, &d.title);
    if (rc)
        return rc;
    int flags = note(&d.title, 0);
    d.title.flags = (flags == MANAGED || flags == ADOPTED) ? flags : 0;
    title_product(id, d.product);
    Status status = {0};
    if (platform_status(&status) || status.title == id || save_info(id, &d.save))
        d.save.flags = SAVE_UNCERTAIN;
    return m3_more(&d, sizeof d) ? OK : IO_ERROR;
}

static uint32_t align64(uint32_t n) {
    return (n + 63) & ~63u;
}

static int inspect(File f, uint32_t length, Title *info, uint32_t *save, char product[16]) {
    uint8_t *b = m3_block;
    if (length < 0x3000 || disk_read(f, 0, b, 0x21))
        return INVALID;
    uint32_t cert = get32(b + 8), tik = get32(b + 12), tmd = get32(b + 16), meta = get32(b + 20);
    uint64_t content = get64(b + 24);
    if (get32(b) != 0x2020 || get32(b + 4) || !(b[32] & 128) || cert > 65536 || tik < 0x1e8 ||
        tik > 65536 || tmd < 0xb34 || tmd > 65536 || meta > 65536 || content < 0xa00 ||
        content > length)
        return INVALID;
    if (disk_read(f, 32, b, 8192))
        return INVALID;
    uint8_t mask = b[0];
    for (int i = 1; i < 8192; i++)
        if (b[i])
            return UNSAFE;
    uint32_t ticket = align64(0x2020) + align64(cert);
    uint32_t manifest = ticket + align64(tik);
    uint32_t ncch = manifest + align64(tmd);
    if (ncch + content + meta != length || disk_read(f, ticket, b, 0x1e8) ||
        get32(b) != 0x04000100 || ((b[0x1e6] << 8) | b[0x1e7]) != info->version ||
        __builtin_bswap64(get64(b + 0x1dc)) != info->title)
        return UNSAFE;
    if (tmd > 0xb94 || disk_read(f, manifest, b, tmd) || get32(b) != 0x04000100 ||
        __builtin_bswap64(get64(b + 0x18c)) != info->title || get32(b + 0x19e) ||
        ((b[0x1dc] << 8) | b[0x1dd]) != info->version)
        return UNSAFE;
    uint32_t count = b[0x1df];
    if (b[0x1de] || b[0x1e0] || b[0x1e1] || count < 1 || count > 3 || tmd != 0xb04 + 48 * count)
        return UNSAFE;
    *save = get32(b + 0x19a);
    uint8_t *parts = b + 0xb04;
    uint32_t pos = ncch;
    int previous = -1;
    for (uint32_t i = 0; i < count; i++, parts += 48) {
        int index = parts[5];
        uint64_t size = __builtin_bswap64(get64(parts + 8));
        if (parts[4] || parts[6] || parts[7] || index <= previous || index > 2 || (!i && index) ||
            size < (i ? 0x200 : 0xa00) || size > length - pos)
            return UNSAFE;
        for (uint32_t j = 0; j < i; j++)
            if (get32(parts) == get32(b + 0xb04 + 48 * j))
                return UNSAFE;
        previous = index;
        mask ^= 128 >> index;
        // The TMD table is at 0xb04. The small header read leaves it intact.
        if (disk_read(f, pos, b, i ? 0x200 : 0x408) || memcmp(b + 0x100, "NCCH", 4) ||
            get32(b + 0x104) * 512ULL != size || get64(b + 0x118) != info->title || b[0x18e] ||
            !(b[0x18f] & 4))
            return UNSAFE;
        if (!i) {
            memcpy(product, b + 0x150, 16);
            if (get64(b + 0x108) != info->title || get32(b + 0x180) != 0x400 ||
                get64(b + 0x400) != info->title || (b[0x18d] & 0xfe) != 2 ||
                get64(b + 0x3c0) != *save)
                return UNSAFE;
        } else if (get32(b + 0x180) || b[0x18d] != (index == 1 ? 9 : 13))
            return UNSAFE;
        pos += size;
    }
    if (mask || pos != ncch + content)
        return UNSAFE;
    info->size = content;
    return OK;
}

// Hashing the staged file or checking a backup may take minutes. Compare
// AM's current registration again after that work, before the first mutation.
static int unchanged(uint64_t id, const Title *before) {
    Title now;
    int rc = title_info(id, &now);
    if (!before && rc == MISSING)
        return OK;
    if (rc)
        return rc;
    return before && !memcmp(&now, before, sizeof now) ? OK : CONFLICT;
}

static int change(uint8_t op, uint8_t *p, size_t n, bool general, const uint8_t *backup) {
    if (n < 12)
        return INVALID;
    Title info = {.title = get64(p), .version = p[8] | (p[9] << 8), .media = 1};
    uint16_t prior = p[10] | (p[11] << 8);
    if (!m3_sd_app(info.title) || (!general && !dev_id(info.title)))
        return UNSAFE;
    bool update = op == UPDATE;
    Title current;
    int rc = title_info(info.title, &current);
    if (op == INSTALL) {
        if (rc != MISSING || prior)
            return rc && rc != MISSING ? rc : CONFLICT;
    } else {
        if (rc)
            return rc;
        if (current.version != prior || (update && info.version <= prior))
            return BAD_VERSION;
        if (!general && note(&current, 0) != MANAGED)
            return UNSAFE;
    }
    Status state = {0};
    if (platform_status(&state) || state.title == info.title)
        return BUSY;
    if (op == UNINSTALL) {
        if (n != 12)
            return INVALID;
        rc = save_check(info.title, backup, 0, false);
        if (!rc)
            rc = unchanged(info.title, &current);
        if (rc)
            return rc;
        if (!m3_alive() || platform_status(&state) || state.title == info.title)
            return BUSY;
        rc = title_remove(info.title);
        if (rc)
            return rc;
        return note(&current, -1);
    }
    char path[M3_PATH];
    if ((op != INSTALL && op != UPDATE) || n <= 44 || !m3_name(p + 44, n - 44, path, false))
        return INVALID;
    uint64_t size, free_space;
    uint32_t save = 0;
    char product[16];
    File file;
    rc = disk_open(&file, path, false, &size);
    if (rc)
        return rc;
    if (size > UINT32_MAX)
        rc = TOO_LARGE;
    if (!rc)
        rc = inspect(file, size, &info, &save, product);
    if (!rc && update && !general) {
        char current_product[16] = {0};
        if (title_product(info.title, current_product) || memcmp(current_product, product, 16))
            rc = UNSAFE;
    }
    if (!rc && save && !general)
        rc = UNSAFE;
    if (!rc)
        rc = disk_space(&free_space);
    if (!rc && free_space < size + save + (1u << 20))
        rc = NO_SPACE;
    uint8_t actual[32];
    if (!rc)
        rc = m3_stream_file(file, 0, size, actual);
    if (!rc && crypto_verify32(actual, p + 12))
        rc = INTEGRITY;
    if (!rc)
        rc = save_check(info.title, update ? backup : NULL, save, update);
    if (!rc)
        rc = unchanged(info.title, update ? &current : NULL);
    if (!rc && (platform_status(&state) || state.title == info.title || !m3_alive()))
        rc = BUSY;
    if (!rc)
        rc = title_install(file, size, &info, update, save, product, actual);
    disk_close(file);
    if (rc)
        return rc;
    rc = title_info(info.title, &current);
    if (rc || current.version != info.version)
        return INTEGRITY;
    if (update && backup && crypto_verify32(backup, m3_zero) &&
        save_check(info.title, backup, 0, false))
        return INTEGRITY;
    return note(&current, general ? ADOPTED : MANAGED);
}

bool m3_title_row(const Title *title, int language) {
    if (language < 0)
        return m3_more(title, sizeof *title);
    uint8_t row[sizeof *title + 512];
    memcpy(row, title, sizeof *title);
    bool ok = title_label(title->title, language, row + sizeof *title);
    return m3_more(row, ok ? sizeof row : sizeof *title);
}

int m3_titles(uint8_t op, uint8_t *p, size_t n) {
    if (op == CATALOG) {
        if ((n != 1 && n != 9) || p[0] >= 12)
            return INVALID;
        if (n == 1)
            return title_list(p[0]);
        uint64_t id = get64(p + 1);
        if ((id >> 32) != 0x40000)
            return UNSAFE;
        Title info;
        int rc = title_info(id, &info);
        if (rc)
            return rc;
        return m3_title_row(&info, p[0]) ? OK : IO_ERROR;
    }
    if (op == TITLES)
        return n ? INVALID : title_list(-1);
    if (op == INSTALL || op == UPDATE)
        return change(op, p, n, false, NULL);
    if (op == MANAGE) {
        // action, exact consent, digest of the backed-up current save (or zero), request
        if (n < 49 || memcmp(p + 1, "YES!", 4) ||
            (p[0] != INSTALL && p[0] != UPDATE && p[0] != UNINSTALL))
            return UNSAFE;
        return change(p[0], p + 37, n - 37, true, p + 5);
    }
    if (op == RUN3DSX) {
        char path[M3_PATH];
        if (n < 6 || !m3_name(p, n, path, false) || memcmp(path + n - 5, ".3dsx", 5))
            return INVALID;
        File f;
        uint64_t size;
        int rc = disk_open(&f, path, false, &size);
        if (rc)
            return rc;
        uint8_t head[32];
        rc = disk_read(f, 0, head, sizeof head);
        disk_close(f);
        if (rc)
            return rc;
        uint32_t header = head[4] | (head[5] << 8), reloc = head[6] | (head[7] << 8);
        uint64_t sum = (uint64_t)get32(head + 16) + get32(head + 20) + get32(head + 24);
        uint32_t bss = get32(head + 28);
        if (memcmp(head, "3DSX", 4) || header < 32 || reloc < 8 || 3 * reloc > 4096 ||
            (reloc & 3) || get32(head + 8) || !get32(head + 16) || bss > get32(head + 24) ||
            sum > (256u << 20) || size < header + 3 * reloc + sum - bss)
            return INVALID;
        return title_run(path);
    }

    if (n < 8)
        return INVALID;
    uint64_t id = get64(p);
    if (op == TITLE_DETAIL && n == 8 && (id >> 32) == 0x40000)
        return detail(id);
    if (!m3_sd_app(id))
        return UNSAFE;
    if (op == ADOPT) {
        if (n != 14 || memcmp(p + 10, "YES!", 4))
            return UNSAFE;
        Title info;
        int rc = title_info(id, &info);
        if (rc)
            return rc;
        if (info.version != (p[8] | (p[9] << 8)))
            return BAD_VERSION;
        return note(&info, ADOPTED);
    }
    if (op == UNINSTALL) {
        if (n != 14 || memcmp(p + 10, "YES!", 4))
            return UNSAFE;
        uint8_t request[12] = {0};
        memcpy(request, p, 8);
        memcpy(request + 10, p + 8, 2);
        return change(UNINSTALL, request, sizeof request, false, NULL);
    }
    if (op == CLOSE)
        return n == 12 && !memcmp(p + 8, "YES!", 4) ? title_close(id) : UNSAFE;
    if (op != LAUNCH || n != 8)
        return INVALID;
    Title info;
    int rc = title_info(id, &info);
    return rc ? rc : title_launch(id);
}
