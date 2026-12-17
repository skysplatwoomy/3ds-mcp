// The same transaction code runs in the CIA and in the isolated host tests.
#include "install.h"
#include <dirent.h>
#include <errno.h>
#include <stdio.h>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>

#define PREVIOUS HOME "/previous.cxi"
#define INITIAL HOME "/config.original"
#define OWNER HOME "/owner.bin"
#define OLD_MOD MOD ".m3old"
#define SYSMODS SD "/luma/sysmodules"

const char *const messages[] = {"Done.",
                                "Need New 3DS XL + SD release.",
                                "Payload size, identity or hash mismatch.",
                                "Unknown Rosalina. No replacement made.",
                                "Check config.ini version / boot flag.",
                                "SD operation failed. Check space / card.",
                                "Another external FIRM or CXI is present.",
                                "No verified rollback copy.",
                                "Create a pairing slot first.",
                                "Interrupted write. Use recovery.",
                                "No matching release in this CIA.",
                                "Commit / config ABI mismatch.",
                                "SD boot.firm differs from release.",
                                "Release changed. Remove service first.",
                                "Expected SD root boot.firm at startup.",
                                "Config conflict. Keep both files. See guide."};
static uint8_t image[MODULE_LIMIT];
static char ini[0x2400];
static uint8_t zeros[64];

typedef struct {
    uint8_t current[32], previous[32], boot[32];
    uint32_t format;
} Ownership;

bool m3_root_boot(const uint16_t path[16]) {
    static const char name[] = "sdmc:/boot.firm";
    _Static_assert(sizeof name == 16, "Root boot path length");
    for (size_t i = 0; i < sizeof name; i++) {
        uint16_t c = path[i];
        if (c >= 'A' && c <= 'Z')
            c += 32;
        if (c != name[i])
            return false;
    }
    return true;
}

bool m3_enabled(void) {
    uint8_t value;
    return m3_read(ENABLED, &value, 1) && value == 1;
}

Outcome m3_select(const Release *profiles, size_t count, Runtime live, const Release **out) {
    *out = NULL;
    if (!live.sd || !live.release || !live.model)
        return NOT_SUPPORTED;
    if (!live.root_boot)
        return WRONG_LAUNCH_PATH;
    for (size_t i = 0; i < count; i++) {
        const Release *p = profiles + i;
        if (live.version != p->version)
            continue;
        if (live.commit != p->commit || live.format != p->format)
            return WRONG_BUILD;
        if (!m3_hash_matches(SD "/boot.firm", p->boot))
            return WRONG_BOOT;
        *out = p;
        return SUCCESS;
    }
    return UNKNOWN_VERSION;
}

static int exists(const char *path) {
    struct stat st;
    if (!stat(path, &st))
        return 1;
    return errno == ENOENT ? 0 : -1;
}
bool m3_present(const char *path) {
    return exists(path) == 1;
}

static size_t load(const char *path, void *out, size_t limit) {
    FILE *f = fopen(path, "rb");
    if (!f)
        return 0;
    size_t size = fread(out, 1, limit, f);
    if (fgetc(f) != EOF || ferror(f))
        size = 0;
    fclose(f);
    return size;
}

bool m3_read(const char *path, void *out, size_t n) {
    return n && load(path, out, n) == n;
}

bool m3_hash_matches(const char *path, const uint8_t expected[32]) {
    FILE *f = fopen(path, "rb");
    if (!f)
        return false;
    crypto_blake2b_ctx ctx;
    crypto_blake2b_init(&ctx, 32);
    uint8_t buf[4096], actual[32];
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, f)))
        crypto_blake2b_update(&ctx, buf, n);
    bool good = !ferror(f);
    fclose(f);
    crypto_blake2b_final(&ctx, actual);
    return good && !crypto_verify32(actual, expected);
}

static void suffix(char *out, const char *path, const char *ext) {
    strcpy(out, path);
    strcat(out, ext);
}

bool m3_save(const char *path, const void *data, size_t n) {
    // Rename is not replace-on-existing in all SD runtimes. Keep the previous
    // object until the new one has been re-opened and verified.
    char temp[256], old[256];
    if (strlen(path) > 240 || !n)
        return false;
    suffix(temp, path, ".m3new");
    suffix(old, path, ".m3old");
    int present = exists(path);
    if (present < 0 || exists(temp) != 0 || exists(old) != 0)
        return false;
    uint8_t hash[32];
    crypto_blake2b(hash, 32, data, n);
    FILE *f = fopen(temp, "wb");
    if (!f)
        return false;
    bool written = fwrite(data, 1, n, f) == n && !fflush(f);
    if (fclose(f) || !written || !m3_hash_matches(temp, hash)) {
        unlink(temp);
        return false;
    }
    if (present && rename(path, old)) {
        unlink(temp);
        return false;
    }
    if (rename(temp, path)) {
        if (present)
            rename(old, path);
        unlink(temp);
        return false;
    }
    if (!m3_hash_matches(path, hash)) {
        unlink(path);
        if (present)
            rename(old, path);
        return false;
    }
    return !present || !unlink(old);
}

static bool ensure_dir(const char *path) {
    if (!mkdir(path, 0700))
        return true;
    struct stat st;
    return errno == EEXIST && !stat(path, &st) && S_ISDIR(st.st_mode);
}

Outcome m3_prepare(void) {
    if (!ensure_dir(SD "/luma") || !ensure_dir(HOME) || !ensure_dir(SYSMODS) ||
        !ensure_dir(SD "/3ds") || !ensure_dir(SD M3_ROOT))
        return IO_FAILURE;
    return SUCCESS;
}

// ARM9 looks up TwlBg by name only in TWL_FIRM's separate module list.
// Preserve an existing DS-mode setup. Never activate it, change its flag
// during removal, or open the file as a native module.
static bool compatible_external(bool allow_existing_twlbg) {
    const char *const firm[] = {SD "/luma/native.firm", SD "/luma/twl.firm", SD "/luma/agb.firm",
                                SD "/luma/safe.firm", SD "/luma/sysupdater.firm"};
    for (unsigned i = 0; i < sizeof firm / sizeof firm[0]; i++)
        if (exists(firm[i]) != 0)
            return false;
    DIR *d = opendir(SYSMODS);
    if (!d)
        return false;
    bool ok = true, found_twlbg = false;
    struct dirent *e;
    for (;;) {
        errno = 0;
        e = readdir(d);
        if (!e) {
            ok = errno == 0;
            break;
        }
        size_t length = strlen(e->d_name);
        if (length < 4 || strcasecmp(e->d_name + length - 4, ".cxi") ||
            !strcasecmp(e->d_name, "rosalina.cxi"))
            continue;
        if (!allow_existing_twlbg || found_twlbg || strcasecmp(e->d_name, "TwlBg.cxi")) {
            ok = false;
            break;
        }
        found_twlbg = true;
        char path[sizeof(SYSMODS "/TwlBg.cxi")];
        suffix(path, SYSMODS "/", e->d_name);
        struct stat st;
        if (stat(path, &st) || !S_ISREG(st.st_mode) || st.st_size <= 0xc00 ||
            st.st_size > 0x600000 || st.st_size % 512) {
            ok = false;
            break;
        }
    }
    return !closedir(d) && ok;
}

static int option(const char *file, const char *section, const char *key) {
    // Accept only a single assignment in the correct section. Preserve all bytes
    // (including comments, trailing whitespace and line endings) except its digit.
    int found = -1;
    bool inside = false;
    for (const char *p = file; *p;) {
        size_t len = strcspn(p, "\r\n");
        const char *q = p;
        p += len;
        p += strspn(p, "\r\n");
        q += strspn(q, " \t");
        if (*q == '[') {
            inside = !strncmp(q, section, strlen(section)) &&
                     strchr("\r\n \t;\0", q[strlen(section)]) != NULL;
            continue;
        }
        if (!inside || strncmp(q, key, strlen(key)))
            continue;
        q += strlen(key);
        q += strspn(q, " \t");
        if (*q != '=')
            continue;
        q++;
        q += strspn(q, " \t");
        if (found != -1 || !(*q >= '0' && *q <= '9'))
            return -1;
        found = q - file;
        q += strspn(q, "0123456789");
        q += strspn(q, " \t");
        if (*q && !strchr(";\r\n", *q))
            return -1;
    }
    return found;
}

static int number(const char *digits) {
    unsigned value = 0;
    size_t len = strspn(digits, "0123456789");
    if (!len || len > 5 || (len > 1 && *digits == '0'))
        return -1;
    for (size_t i = 0; i < len; i++)
        value = value * 10 + (digits[i] - '0');
    return value > 65535 ? -1 : (int)value;
}

static int config(const char *file, size_t *n, uint32_t expected) {
    *n = load(file, ini, sizeof ini - 1);
    if (!*n || memchr(ini, 0, *n))
        return -1;
    ini[*n] = 0;
    int major = option(ini, "[meta]", "config_version_major");
    int minor = option(ini, "[meta]", "config_version_minor");
    int flag = option(ini, "[boot]", "enable_external_firm_and_modules");
    if (major < 0 || minor < 0 || flag < 0 || ini[flag] > '1' ||
        strspn(ini + flag, "0123456789") != 1 || number(ini + major) != (int)(expected >> 16) ||
        number(ini + minor) != (int)(expected & 65535))
        return -1;
    return flag;
}

static bool known(const char *path) {
    Ownership owner;
    return m3_read(OWNER, &owner, sizeof owner) &&
           (m3_hash_matches(path, owner.current) || m3_hash_matches(path, owner.previous));
}
bool m3_owned(void) {
    return known(MOD);
}

static size_t validated(const char *path, const uint8_t *digest) {
    size_t n = load(path, image, sizeof image);
    if (n < 0xc00 || n % 512 || memcmp(image + 0x100, "NCCH", 4) ||
        get32(image + 0x104) != n / 512 || memcmp(image + 0x200, "rosalina", 8) ||
        get32(image + 0x210) != 0x14000000)
        return 0;
    uint8_t actual[32];
    crypto_blake2b(actual, 32, image, n);
    if (digest && crypto_verify32(digest, actual))
        return 0;
    return n;
}

static bool interrupted(const char *path);
static bool pending_setup(void) {
    return interrupted(CONFIG) || interrupted(MOD) || interrupted(PEERS) || interrupted(OWNER) ||
           interrupted(INITIAL) || interrupted(PREVIOUS) || interrupted(ENABLED);
}

Outcome m3_enable(const Release *profile) {
    if (!profile || !m3_hash_matches(SD "/boot.firm", profile->boot))
        return WRONG_BOOT;
    const char *source = profile->source;
    const uint8_t *digest = profile->digest;
    if (m3_prepare())
        return IO_FAILURE;
    if (pending_setup())
        return RECOVERY_REQUIRED;
    size_t len;
    int flag = config(CONFIG, &len, profile->format);
    if (flag < 0)
        return BAD_CONFIG;
    if (!compatible_external(ini[flag] == '1'))
        return OTHER_EXTERNAL;
    size_t length = validated(source, digest);
    if (!length || length > profile->limit)
        return INVALID_PAYLOAD;
    bool old = exists(MOD) != 0;
    if (old && !known(MOD))
        return FOREIGN_MODULE;
    Ownership owner = {0};
    bool registered = exists(OWNER) != 0;
    if (registered && (!m3_read(OWNER, &owner, sizeof owner) || owner.format != profile->format ||
                       crypto_verify32(owner.boot, profile->boot)))
        return CROSS_RELEASE;
    Credentials keys = {0};
    bool paired = m3_read(PEERS, &keys, sizeof keys) && memcmp(&keys, zeros, sizeof keys);
    crypto_wipe(&keys, sizeof keys);
    if (!paired)
        return NO_KEYS;
    if (registered) {
        size_t original;
        if (config(INITIAL, &original, profile->format) < 0)
            return RECOVERY_REQUIRED;
        // config() reuses the INI buffer. Reload to preserve current user settings.
        flag = config(CONFIG, &len, profile->format);
        if (flag < 0)
            return BAD_CONFIG;
        if (!compatible_external(ini[flag] == '1'))
            return OTHER_EXTERNAL;
    } else if (!m3_save(INITIAL, ini, len))
        return IO_FAILURE;
    memcpy(owner.current, digest, 32);
    memcpy(owner.boot, profile->boot, 32);
    owner.format = profile->format;
    if (!old || !m3_hash_matches(MOD, digest)) {
        if (old) {
            size_t previous = validated(MOD, NULL);
            if (!previous || !m3_save(PREVIOUS, image, previous))
                return IO_FAILURE;
            crypto_blake2b(owner.previous, 32, image, previous);
        }
        size_t n = validated(source, digest);
        if (!n || !m3_save(OWNER, &owner, sizeof owner) || !m3_save(MOD, image, n))
            return IO_FAILURE;
    }
    if (ini[flag] == '0') {
        ini[flag] = '1';
        if (!m3_save(CONFIG, ini, len))
            return IO_FAILURE;
    }
    uint8_t enable = 1;
    return m3_save(ENABLED, &enable, 1) ? SUCCESS : IO_FAILURE;
}

static bool erase(const char *path) {
    return !unlink(path) || errno == ENOENT;
}

Outcome m3_disable(void) {
    return erase(ENABLED) ? SUCCESS : IO_FAILURE;
}

Outcome m3_uninstall(bool forget) {
    if (m3_disable())
        return IO_FAILURE;
    if (exists(MOD) != 0 && !known(MOD))
        return FOREIGN_MODULE;
    Ownership owner;
    if (!m3_read(OWNER, &owner, sizeof owner))
        return FOREIGN_MODULE;
    if (pending_setup())
        return RECOVERY_REQUIRED;
    if (!erase(MOD))
        return IO_FAILURE;
    if (forget && (!erase(PEERS) || !erase(PEERS ".m3old") || !erase(PEERS ".m3new")))
        return IO_FAILURE;
    size_t n;
    int i = config(INITIAL, &n, owner.format);
    if (i < 0)
        return BAD_CONFIG;
    char original = ini[i];
    i = config(CONFIG, &n, owner.format);
    if (i < 0)
        return BAD_CONFIG;
    // Preserve subsequently installed external modules and unrelated settings.
    if (original == '0' && ini[i] == '1' && compatible_external(false)) {
        ini[i] = '0';
        if (!m3_save(CONFIG, ini, n))
            return IO_FAILURE;
    }
    if (!erase(OWNER) || !erase(PREVIOUS))
        return IO_FAILURE;
    return SUCCESS;
}

Outcome m3_rollback(const Release *profile) {
    if (pending_setup())
        return RECOVERY_REQUIRED;
    Ownership owner;
    if (!profile || !m3_hash_matches(SD "/boot.firm", profile->boot))
        return WRONG_BOOT;
    if (!m3_read(OWNER, &owner, sizeof owner) || !m3_owned() ||
        !m3_hash_matches(PREVIOUS, owner.previous))
        return NO_ROLLBACK;
    if (owner.format != profile->format || crypto_verify32(owner.boot, profile->boot))
        return CROSS_RELEASE;
    size_t cfgsize;
    int flag = config(CONFIG, &cfgsize, profile->format);
    if (flag < 0)
        return BAD_CONFIG;
    if (!compatible_external(ini[flag] == '1'))
        return OTHER_EXTERNAL;
    if (m3_disable())
        return IO_FAILURE;
    size_t n = validated(PREVIOUS, NULL);
    if (!n || n > profile->limit || !m3_save(MOD, image, n))
        return IO_FAILURE;
    return SUCCESS;
}

Outcome m3_resume(const Release *profile) {
    if (!profile || !m3_hash_matches(SD "/boot.firm", profile->boot))
        return WRONG_BOOT;
    Ownership owner;
    if (!m3_read(OWNER, &owner, sizeof owner) || !m3_owned())
        return FOREIGN_MODULE;
    if (owner.format != profile->format || crypto_verify32(owner.boot, profile->boot))
        return CROSS_RELEASE;
    if (pending_setup())
        return RECOVERY_REQUIRED;
    size_t size;
    int flag = config(CONFIG, &size, profile->format);
    if (flag < 0 || ini[flag] != '1')
        return BAD_CONFIG;
    if (!compatible_external(true))
        return OTHER_EXTERNAL;
    size = validated(MOD, NULL);
    if (!size || size > profile->limit)
        return INVALID_PAYLOAD;
    Credentials keys = {0};
    bool valid = m3_read(PEERS, &keys, sizeof keys) && memcmp(&keys, zeros, sizeof keys);
    crypto_wipe(&keys, sizeof keys);
    if (!valid)
        return NO_KEYS;
    uint8_t enabled = 1;
    return m3_save(ENABLED, &enabled, 1) ? SUCCESS : IO_FAILURE;
}

static bool interrupted(const char *path) {
    char old[256], temp[256];
    suffix(old, path, ".m3old");
    suffix(temp, path, ".m3new");
    return exists(old) != 0 || exists(temp) != 0;
}

Outcome m3_recover(const Release *profile) {
    if (m3_disable())
        return IO_FAILURE;
    const char *files[] = {OWNER, MOD, CONFIG, PEERS, INITIAL, PREVIOUS, ENABLED};
    for (unsigned i = 0; i < sizeof files / sizeof files[0]; i++) {
        const char *path = files[i];
        char old[256], temp[256];
        suffix(old, path, ".m3old");
        suffix(temp, path, ".m3new");
        if (exists(old) < 0 || exists(temp) < 0)
            return IO_FAILURE;
        if (m3_present(old)) {
            if (!strcmp(path, ENABLED)) {
                if (!erase(old))
                    return IO_FAILURE;
            } else {
                int present = exists(path);
                if (present < 0)
                    return IO_FAILURE;
                const char *candidate = present ? path : old;
                if (!strcmp(path, PEERS)) {
                    Credentials keys;
                    bool complete = m3_read(candidate, &keys, sizeof keys);
                    crypto_wipe(&keys, sizeof keys);
                    if (!complete)
                        return RECOVERY_REQUIRED;
                }
                if (!strcmp(path, OWNER)) {
                    Ownership owner;
                    if (!m3_read(candidate, &owner, sizeof owner))
                        return RECOVERY_REQUIRED;
                    if (!profile || owner.format != profile->format ||
                        crypto_verify32(owner.boot, profile->boot))
                        return CROSS_RELEASE;
                    const char *installed = m3_present(MOD) ? MOD : OLD_MOD;
                    if (exists(installed) != 0 && !m3_hash_matches(installed, owner.current) &&
                        !m3_hash_matches(installed, owner.previous))
                        return FOREIGN_MODULE;
                }
                if (!strcmp(path, PREVIOUS) && !validated(candidate, NULL))
                    return INVALID_PAYLOAD;
                if (!strcmp(path, MOD)) {
                    Ownership owner;
                    if (!known(old) || (present && !known(path)) ||
                        !m3_read(OWNER, &owner, sizeof owner))
                        return FOREIGN_MODULE;
                    if (!profile || !m3_hash_matches(SD "/boot.firm", profile->boot) ||
                        owner.format != profile->format ||
                        crypto_verify32(owner.boot, profile->boot))
                        return CROSS_RELEASE;
                    size_t size = validated(old, NULL);
                    if (!size || size > profile->limit)
                        return INVALID_PAYLOAD;
                    size_t config_size;
                    int flag = config(CONFIG, &config_size, profile->format);
                    if (!compatible_external(flag >= 0 && ini[flag] == '1'))
                        return OTHER_EXTERNAL;
                }
                if (!strcmp(path, CONFIG) || !strcmp(path, INITIAL)) {
                    size_t size;
                    int flag = profile ? config(candidate, &size, profile->format) : -1;
                    if (flag < 0)
                        return BAD_CONFIG;
                    // Boot may recreate config.ini between our two renames. Only
                    // retire the prior file for our single-character flag edit.
                    if (present && !strcmp(path, CONFIG)) {
                        if (load(old, image, sizeof image) != size ||
                            (image[flag] != '0' && image[flag] != '1'))
                            return CONFIG_CONFLICT;
                        image[flag] = ini[flag];
                        if (memcmp(image, ini, size))
                            return CONFIG_CONFLICT;
                    }
                }
                if (present) {
                    if (!erase(old))
                        return IO_FAILURE;
                } else if (rename(old, path))
                    return IO_FAILURE;
            }
        }
        if (!erase(temp))
            return IO_FAILURE;
    }
    return SUCCESS;
}
