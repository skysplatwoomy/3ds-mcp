// Compiled against the identical generated whitelist as the ARM manager.
#include "install.h"
#include "payload.h"
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
int main(int argc, char **argv) {
    if (argc != 9 || access(".test-only", F_OK))
        return 64;
    uint16_t path[16];
    if (strlen(argv[7]) != 15)
        return 65;
    for (int i = 0; i < 16; i++)
        path[i] = (unsigned char)argv[7][i];
    Runtime runtime = {.version = strtoul(argv[1], NULL, 0),
                       .commit = strtoul(argv[2], NULL, 0),
                       .format = strtoul(argv[3], NULL, 0),
                       .release = atoi(argv[4]),
                       .sd = atoi(argv[5]),
                       .model = atoi(argv[6]),
                       .root_boot = m3_root_boot(path)};
    const Release *selected = NULL;
    Outcome rc = m3_select(releases, sizeof releases / sizeof releases[0], runtime, &selected);
    if (rc) {
        if (selected)
            return 63;
        puts(messages[rc]);
        return rc;
    }
    Release local = *selected;
    local.source += 7; // map romfs:/file to ./file in this isolated test
    if (!strcmp(argv[8], "install"))
        rc = m3_enable(&local);
    if (!strcmp(argv[8], "rollback"))
        rc = m3_rollback(&local);
    puts(selected->label);
    return rc;
}
