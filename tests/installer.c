#include "install.h"
#include <stdio.h>
#include <unistd.h>
#include <stdlib.h>
#include <errno.h>

// Only the host transaction test object redirects these libc calls. Stop the
// child at a chosen write or directory change without running cleanup handlers.
static int remaining;
// A negative step returns a single short write or error without killing the child.
static bool io_failure(void) {
    if (remaining >= 0 || ++remaining != 0)
        return false;
    errno = EIO;
    return true;
}
static void boundary(void) {
    if (remaining > 0 && !--remaining)
        _Exit(86);
}
int test_rename(const char *src, const char *dest) {
    if (io_failure())
        return -1;
    int rc = rename(src, dest);
    if (!rc)
        boundary();
    return rc;
}
int test_unlink(const char *path) {
    if (io_failure())
        return -1;
    int rc = unlink(path);
    if (!rc)
        boundary();
    return rc;
}
size_t test_write(const void *data, size_t size, size_t count, FILE *out) {
    if (io_failure())
        return fwrite(data, size, count / 2, out);
    if (remaining == 1) {
        size_t bytes = count * size / 2;
        if (fwrite(data, 1, bytes, out) != bytes || fflush(out))
            _Exit(87);
    }
    boundary();
    size_t n = fwrite(data, size, count, out);
    if (remaining == 1 && (n != count || fflush(out)))
        _Exit(87);
    boundary();
    return n;
}

int main(int argc, char **argv) {
    // Never operate on a real SD tree. Tests create a unique temporary directory.
    if ((argc != 2 && argc != 3) || access(".test-only", F_OK) != 0)
        return 64;
    if (argc == 3)
        remaining = atoi(argv[2]);
    Outcome rc = IO_FAILURE;
    Release profile = {.source = "module", .limit = 109056, .format = 0x30010};
    crypto_blake2b(profile.boot, 32, (const uint8_t *)"test", 4);

    if (!strcmp(argv[1], "prepare"))
        rc = m3_prepare();
    if (!strcmp(argv[1], "install")) {
        uint8_t *hash = profile.digest;
        if (!m3_read("expected", hash, 32))
            return 65;
        rc = m3_enable(&profile);
    }
    if (!strcmp(argv[1], "rotate")) {
        Credentials keys = {0};
        if (m3_read(PEERS, &keys, sizeof keys)) {
            memset(keys.key[1], 0xa5, 16);
            if (m3_save(PEERS, &keys, sizeof keys))
                rc = SUCCESS;
            crypto_wipe(&keys, sizeof keys);
        }
    }
    if (!strcmp(argv[1], "disable"))
        rc = m3_disable();
    if (!strcmp(argv[1], "uninstall"))
        rc = m3_uninstall(true);
    if (!strcmp(argv[1], "rollback"))
        rc = m3_rollback(&profile);
    if (!strcmp(argv[1], "recover"))
        rc = m3_recover(&profile);
    if (!strcmp(argv[1], "resume"))
        rc = m3_resume(&profile);
    if (argc == 3 && !remaining && rc == SUCCESS)
        return 89; // An injected IO error was silently ignored.
    puts(messages[rc]);
    return rc;
}
