#include "store.h"

uint8_t m3_block[M3_BLOCK] __attribute__((aligned(8)));
static struct {
    File file;
    bool active, private_ready;
    uint32_t size, offset;
    char dest[M3_PATH];
    uint8_t previous[32], expected[32];
} upload;

// These names are outside the accepted namespace. A power loss never causes
// a previous copy to be silently overwritten by the next transaction.
#define TEMP ".m3-part"
#define BACK ".m3-previous"

bool m3_path_valid(const char *name, bool allow_root) {
    if (!*name)
        return allow_root;
    size_t segment = 0;
    for (size_t i = 0;; i++) {
        if (i >= M3_PATH)
            return false;
        char c = name[i];
        if (c == '/' || !c) {
            if (!segment || name[i - 1] == '.' || name[i - 1] == ' ')
                return false;
            if (!c)
                break;
            segment = 0;
        } else {
            if (!(c >= 'a' && c <= 'z') && !(c >= 'A' && c <= 'Z') && !(c >= '0' && c <= '9') &&
                c != '-' && c != '_' && !(segment && (c == '.' || c == ' ')))
                return false;
            if (++segment > 96)
                return false;
        }
    }
    return true;
}

bool m3_name(const uint8_t *p, size_t n, char out[M3_PATH], bool allow_root) {
    if (n >= M3_PATH || memchr(p, 0, n))
        return false;
    memcpy(out, p, n);
    out[n] = 0;
    return m3_path_valid(out, allow_root);
}

int m3_entry(const char *name, bool dir, uint64_t size) {
    if (!m3_path_valid(name, false) || strchr(name, '/'))
        return OK;
    uint8_t entry[M3_PATH + 9];
    entry[0] = dir;
    memcpy(entry + 1, &size, 8);
    memcpy(entry + 9, name, strlen(name));
    return m3_more(entry, 9 + strlen(name)) ? OK : IO_ERROR;
}

int m3_stream_file(File f, uint32_t offset, uint32_t count, uint8_t *digest) {
    crypto_blake2b_ctx hash;
    if (digest)
        crypto_blake2b_init(&hash, 32);
    while (count) {
        uint32_t size = count > M3_DATA ? M3_DATA : count;
        int rc = disk_read(f, offset, m3_block, size);
        if (rc)
            return rc;
        if (digest) {
            crypto_blake2b_update(&hash, m3_block, size);
            if (!m3_alive())
                return CANCELLED;
        } else if (!m3_more(m3_block, size))
            return IO_ERROR;
        offset += size;
        count -= size;
    }
    if (digest)
        crypto_blake2b_final(&hash, digest);
    return OK;
}

int m3_file_hash(const char *path, uint8_t digest[32], uint64_t *size) {
    File f;
    int rc = disk_open(&f, path, false, size);
    if (rc)
        return rc;
    rc = *size > UINT32_MAX ? TOO_LARGE : m3_stream_file(f, 0, *size, digest);
    int close_rc = disk_close(f);
    return rc ? rc : close_rc;
}

static int check_existing(const char *path, const uint8_t expected[32]) {
    uint64_t size;
    uint8_t actual[32];
    if (!crypto_verify32(expected, m3_zero)) {
        File f;
        int rc = disk_open(&f, path, false, &size);
        if (rc == MISSING)
            return OK;
        if (!rc)
            disk_close(f);
        return rc ? rc : CONFLICT;
    }
    int rc = m3_file_hash(path, actual, &size);
    return rc ? rc : crypto_verify32(actual, expected) ? CONFLICT : OK;
}

// A private restore uses the already verified upload temporary file in the
// same admin session. A developer can never list or read this path.
int m3_restore_open(File *file, uint64_t *size) {
    if (m3_role != ADMIN || !upload.private_ready)
        return UNSAFE;
    return disk_open(file, TEMP, false, size);
}

void m3_abort(void) {
    if (upload.private_ready) {
        disk_delete(TEMP);
        upload.private_ready = false;
    }
    if (upload.active) {
        disk_close(upload.file);
        disk_delete(TEMP);
        upload.active = false;
    }
}

static int begin(const uint8_t *p, size_t n) {
    if (n == 68 && m3_role == ADMIN && !crypto_verify32(p + 36, m3_zero))
        upload.dest[0] = 0;
    else if (n <= 68 || !m3_name(p + 68, n - 68, upload.dest, false))
        return INVALID;
    upload.size = get32(p);
    memcpy(upload.expected, p + 4, 32);
    memcpy(upload.previous, p + 36, 32);
    upload.offset = 0;
    uint64_t space;
    int rc = disk_space(&space);
    if (!rc && space < upload.size + UINT64_C(65536))
        return NO_SPACE;
    if (!rc && *upload.dest)
        rc = check_existing(upload.dest, upload.previous);
    if (!rc)
        rc = check_existing(BACK, m3_zero);
    if (!rc)
        rc = disk_open(&upload.file, TEMP, true, &space);
    upload.active = !rc;
    return rc;
}

static int commit(void) {
    if (upload.offset != upload.size)
        return INTEGRITY;
    upload.active = false;
    int rc = disk_close(upload.file);
    if (!rc)
        rc = check_existing(TEMP, upload.expected);
    if (rc == CONFLICT)
        rc = INTEGRITY;
    if (!rc && !*upload.dest) {
        upload.private_ready = true;
        return OK;
    }
    if (!rc)
        rc = check_existing(upload.dest, upload.previous);
    bool replace = crypto_verify32(upload.previous, m3_zero) != 0;
    if (!rc && replace)
        rc = disk_rename(upload.dest, BACK);
    if (!rc) {
        rc = disk_rename(TEMP, upload.dest);
        if (replace) {
            if (rc) {
                if (disk_rename(BACK, upload.dest))
                    rc = UNSAFE;
            } else
                rc = disk_delete(BACK);
        }
    }
    if (rc)
        disk_delete(TEMP);
    return rc;
}

int m3_storage(uint8_t op, uint8_t *p, size_t n) {
    char path[M3_PATH], dest[M3_PATH];
    uint64_t size = 0;
    int rc;
    if (op == ABORT) {
        m3_abort();
        return OK;
    }
    if (op == CHUNK || op == COMMIT) {
        if (!upload.active)
            return CONFLICT;
        if (op == COMMIT)
            return n ? INVALID : commit();
        if (!n || n > upload.size - upload.offset)
            return INVALID;
        rc = disk_write(upload.file, upload.offset, p, n);
        if (!rc)
            upload.offset += n;
        return rc;
    }
    if (upload.active || upload.private_ready)
        return BUSY;
    if (op == PUT)
        return begin(p, n);
    if (op == SPACE) {
        if (n)
            return INVALID;
        rc = disk_space(&size);
        return rc ? rc : m3_more(&size, 8) ? OK : IO_ERROR;
    }
    if (op == MOVE) {
        if (!n || p[0] >= n || !m3_name(p + 1, p[0], path, false) ||
            !m3_name(p + 1 + p[0], n - 1 - p[0], dest, false))
            return INVALID;
        return disk_rename(path, dest);
    }
    size_t prefix = op == REMOVE ? 32 : op == READ ? 8 : 0;
    if (n < prefix || !m3_name(p + prefix, n - prefix, path, op == LIST))
        return INVALID;
    switch (op) {
    case LIST:
        return disk_list(path);
    case MKDIR:
        return disk_mkdir(path);
    case REMOVE:
        if (!crypto_verify32(p, m3_zero))
            return UNSAFE;
        rc = check_existing(path, p);
        return rc ? rc : disk_delete(path);
    case HASH: {
        uint8_t hash[40];
        rc = m3_file_hash(path, hash + 8, &size);
        memcpy(hash, &size, 8);
        return rc ? rc : m3_more(hash, 40) ? OK : IO_ERROR;
    }
    case READ: {
        uint32_t offset = get32(p), count = get32(p + 4);
        File f;
        rc = disk_open(&f, path, false, &size);
        if (rc)
            return rc;
        if (offset > size || size > UINT32_MAX)
            rc = INVALID;
        else
            rc = m3_stream_file(f, offset, count < size - offset ? count : size - offset, NULL);
        int close_rc = disk_close(f);
        return rc ? rc : close_rc;
    }
    default:
        return UNSUPPORTED;
    }
}
