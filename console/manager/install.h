#pragma once
#include "m3.h"

#ifdef __3DS__
#define SD "sdmc:"
#else
#define SD "."
#endif
#define HOME SD M3_PRIVATE
#define MOD SD "/luma/sysmodules/rosalina.cxi"
#define CONFIG SD "/luma/config.ini"
#define PEERS HOME "/peers.bin"
#define ENABLED HOME "/enabled"
#define MODULE_LIMIT 110080
#define MANAGER_VERSION "0.1.0"

typedef enum {
    SUCCESS,
    NOT_SUPPORTED,
    INVALID_PAYLOAD,
    FOREIGN_MODULE,
    BAD_CONFIG,
    IO_FAILURE,
    OTHER_EXTERNAL,
    NO_ROLLBACK,
    NO_KEYS,
    RECOVERY_REQUIRED,
    UNKNOWN_VERSION,
    WRONG_BUILD,
    WRONG_BOOT,
    CROSS_RELEASE,
    WRONG_LAUNCH_PATH,
    CONFIG_CONFLICT
} Outcome;
typedef struct {
    const char *label, *source;
    uint32_t version, commit, format, limit;
    uint8_t boot[32], digest[32];
} Release;
typedef struct {
    uint32_t version, commit, format;
    bool release, sd, model, root_boot;
} Runtime;
extern const char *const messages[];
Outcome m3_select(const Release *profiles, size_t count, Runtime live, const Release **out);

bool m3_present(const char *path);
bool m3_read(const char *path, void *data, size_t n);
bool m3_save(const char *path, const void *data, size_t n);
bool m3_hash_matches(const char *path, const uint8_t expected[32]);
bool m3_owned(void);
Outcome m3_prepare(void);
Outcome m3_enable(const Release *profile);
Outcome m3_disable(void);
Outcome m3_uninstall(bool forget);
Outcome m3_rollback(const Release *profile);
Outcome m3_recover(const Release *profile);
Outcome m3_resume(const Release *profile);
bool m3_root_boot(const uint16_t path[16]);
bool m3_enabled(void);
