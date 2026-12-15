#include "install.h"
#include <stdio.h>
#include <unistd.h>

int main(int argc, char **argv) {
    // Never operate on a real SD tree. Tests create a unique temporary directory.
    if (argc != 2 || access(".test-only", F_OK) != 0)
        return 64;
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
    puts(messages[rc]);
    return rc;
}
