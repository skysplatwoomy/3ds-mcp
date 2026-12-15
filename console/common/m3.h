#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include "monocypher.h"

// Both target architectures are little endian. Use memcpy for unaligned wire fields.
#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error "3ds-mcp requires little-endian targets"
#endif

#define M3_PORT 17483
#define M3_MAGIC "M3DS\1\0"
#define M3_PROBE "M3F?\1\0"
#define M3_ANSWER "M3F!\1\0"
#define M3_MAX 8192
#define M3_DATA (M3_MAX - 1)
#define M3_PATH 192
#define M3_ROOT "/3ds/3ds-mcp"
#define M3_PRIVATE "/luma/3ds-mcp"
#define M3_MANAGER 0x000400000F73D000ULL
#define M3_FRAME ((400 + 320) * 240 * 3)
#define M3_BIT(op) (UINT64_C(1) << (op))
#define M3_OPS(first, last) ((M3_BIT((last) + 1)) - M3_BIT(first))

enum Role { OBSERVER, PLAYER, DEVELOPER, ADMIN };
enum Backend { SIMULATOR, ROSALINA };
enum Op {
    PING = 1,
    STATUS,
    CAPTURE,
    INPUT,
    LIST = 8,
    READ,
    HASH,
    SPACE,
    PUT,
    CHUNK,
    COMMIT,
    ABORT,
    MKDIR,
    MOVE,
    REMOVE,
    TITLES = 20,
    LAUNCH,
    CLOSE,
    RUN3DSX,
    INSTALL,
    UPDATE,
    UNINSTALL,
    REBOOT = 28,
    SHUTDOWN,
    CRASH_LIST,
    CRASH_READ,
    TITLE_DETAIL = 32,
    ADOPT,
    MANAGE,
    SAVE_EXPORT,
    SAVE_RESTORE,
    SYSTEM,
    CATALOG,
    PACKED,
    SIM_TRACE = 40,
    PROGRESS = 41
};
enum Error {
    OK,
    MORE,
    INVALID,
    DENIED,
    UNSUPPORTED,
    MISSING,
    CONFLICT,
    IO_ERROR,
    NO_SPACE,
    BUSY,
    INTEGRITY,
    PLATFORM,
    UNSAFE,
    CANCELLED,
    TOO_LARGE,
    BAD_VERSION,
    WORKING
};

typedef struct {
    uint8_t key[4][16]; // Zero disables a slot. Role is determined on the device.
} Credentials;

typedef struct {
    uint16_t keys;
    int16_t x, y, cx, cy, rx, ry;
    uint16_t ms;
} Pad;
_Static_assert(sizeof(Pad) == 16, "pad layout");
#define M3_NEUTRAL ((Pad){.x = -1, .y = -1})

typedef struct __attribute__((packed)) {
    uint64_t title;
    uint32_t pid, applet, uptime_ms, kernel;
    uint16_t battery_mv;
    uint8_t media, battery, flags, model;
    uint16_t reserved;
} Status;
_Static_assert(sizeof(Status) == 32, "status layout");

typedef struct __attribute__((packed)) {
    uint64_t title, size;
    uint16_t version;
    uint8_t media, flags;
} Title;
_Static_assert(sizeof(Title) == 20, "title layout");

static inline uint32_t get32(const void *p) {
    uint32_t v;
    memcpy(&v, p, 4);
    return v;
}
static inline uint64_t get64(const void *p) {
    uint64_t v;
    memcpy(&v, p, 8);
    return v;
}

extern uint8_t m3_data[M3_MAX + 18];
extern uint32_t m3_native;
extern const uint64_t platform_ops;
extern const uint8_t platform_id;
extern uint8_t m3_role;
extern const uint8_t m3_zero[32];

// One authenticated peer at a time. The caller owns the sockets and key store.
void m3_serve(int fd, const Credentials *keys);
bool m3_more(const void *src, size_t n);
bool m3_alive(void);
bool m3_path_valid(const char *name, bool allow_root);
void m3_pack_pad(const Pad *pad, uint32_t out[4]);
int m3_storage(uint8_t op, uint8_t *body, size_t n);
void m3_abort(void);
int m3_titles(uint8_t op, uint8_t *body, size_t n);

uint32_t platform_ms(void);
bool platform_random(void *p, size_t n);
bool platform_ready(void);
int platform_status(Status *out);
int platform_frame(uint8_t **frame);
void platform_frame_free(uint8_t *frame);
int platform_input(const Pad *pad);
void platform_release(void);
int platform_command(uint8_t op, uint8_t *body, size_t n);
void platform_power(uint8_t op);

// poll: -1 peer/transport lost, 0 no events, 1 data/readiness
int net_poll(int fd, bool write, unsigned ms);
int net_io(int fd, bool write, void *buf, unsigned len);
