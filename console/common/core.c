#include "m3.h"
#include "saves.h"

uint8_t m3_data[M3_MAX + 18] __attribute__((aligned(8)));
uint32_t m3_native;
uint8_t m3_role;
const uint8_t m3_zero[32] = {0};
static int peer;
static bool failed;
static uint8_t tx[32], rx[32];
static uint64_t tx_id, rx_id;
static uint8_t power;
static bool holding;
static uint32_t lease, last_progress;
static bool progress;

static void neutral(void) {
    platform_release();
    holding = false;
}

static bool ready(void) {
    if (holding && (int32_t)(platform_ms() - lease) >= 0) {
        neutral();
        failed = true;
    }
    return !failed && platform_ready();
}

static bool transfer(void *p, size_t size, bool write, uint32_t timeout) {
    uint32_t start = platform_ms();
    while (size && ready() && platform_ms() - start < timeout) {
        int event = net_poll(peer, write, 25);
        if (event < 0)
            break;
        if (!event)
            continue;
        int n = net_io(peer, write, p, size);
        if (n <= 0 || (size_t)n > size)
            break;
        size -= n;
        p = (uint8_t *)p + n;
    }
    if (size)
        failed = true;
    return !failed;
}

static bool send_to(uint8_t *packet, uint8_t result, const void *data, size_t size) {
    if (failed || size > M3_DATA || tx_id == UINT64_MAX)
        return false;
    uint8_t nonce[24] = {0};
    memcpy(nonce, &tx_id, 8);
    tx_id++;
    uint16_t length = size + 1;
    memcpy(packet, &length, 2);
    packet[2] = result;
    if (size && data != packet + 3)
        memmove(packet + 3, data, size);
    crypto_aead_lock(packet + 2, packet + 2 + length, tx, nonce, packet, 2, packet + 2, length);
    return transfer(packet, length + 18, true, 3000);
}

static bool send_record(uint8_t result, const void *data, size_t size) {
    return send_to(m3_data, result, data, size);
}

bool m3_alive(void) {
    // No pipelining. A pending incoming record during a long action cancels it.
    if (!ready() || net_poll(peer, false, 0) != 0)
        return false;
    if (progress && platform_ms() - last_progress >= 2000) {
        // The caller still needs the authenticated request in m3_data.
        uint8_t packet[19];
        last_progress = platform_ms();
        return send_to(packet, WORKING, NULL, 0);
    }
    return true;
}

bool m3_more(const void *src, size_t n) {
    return send_record(MORE, src, n);
}

static uint16_t receive_record(void) {
    uint8_t nonce[24] = {0};
    memcpy(nonce, &rx_id, 8);
    if (rx_id == UINT64_MAX || !transfer(m3_data, 2, false, 15000))
        return 0;
    rx_id++;
    uint16_t n;
    memcpy(&n, m3_data, 2);
    if (n == 0 || n > M3_MAX || !transfer(m3_data + 2, n + 16, false, 2500))
        return 0;
    if (crypto_aead_unlock(m3_data + 2, m3_data + 2 + n, rx, nonce, m3_data, 2, m3_data + 2, n))
        return 0;
    return n;
}

static bool handshake(const Credentials *keys) {
    uint8_t transcript[39] = M3_MAGIC;
    if (!platform_random(transcript + 6, 16) || !transfer(transcript, 22, true, 2000) ||
        !transfer(transcript + 22, 16, false, 2000) || !transfer(m3_data, 32, false, 2000))
        return false;

    uint8_t proof[32];
    m3_role = 255;
    for (int i = 0; i < 4; i++) {
        crypto_blake2b_keyed(proof, 32, keys->key[i], 16, transcript, sizeof transcript);
        if (!crypto_verify32(proof, m3_data) && crypto_verify16(keys->key[i], m3_zero))
            m3_role = i;
    }
    crypto_wipe(proof, sizeof proof);
    if (m3_role > ADMIN)
        return false;
    transcript[38] = 1;
    crypto_blake2b_keyed(rx, 32, keys->key[m3_role], 16, transcript, sizeof transcript);
    transcript[38] = 2;
    crypto_blake2b_keyed(tx, 32, keys->key[m3_role], 16, transcript, sizeof transcript);
    tx_id = rx_id = 0;
    uint8_t caps[12] = {m3_role, platform_id, M3_MAX & 255, M3_MAX >> 8};
    memcpy(caps + 4, &platform_ops, 8);
    return send_record(OK, caps, sizeof caps);
}

static bool valid_pad(const Pad *p) {
    if (p->keys & 0x8000)
        return false;
    if (!(p->x == -1 && p->y == -1) && (p->x < 0 || p->x >= 320 || p->y < 0 || p->y >= 240))
        return false;
    return p->cx >= -1000 && p->cx <= 1000 && p->cy >= -1000 && p->cy <= 1000 && p->rx >= -1000 &&
           p->rx <= 1000 && p->ry >= -1000 && p->ry <= 1000;
}

static unsigned stick(int v) {
    return v < 0 ? 0 : v > 255 ? 255 : (unsigned)v;
}

// Match Luma InputRedirectionClient-Qt. The C-stick axes are rotated 45 degrees.
void m3_pack_pad(const Pad *p, uint32_t out[4]) {
    out[0] = 0xfff ^ (p->keys & 0xfff);
    out[1] = p->x < 0 ? 0x2000000 : 0x1000000 | ((p->y * 4095 / 240) << 12) | (p->x * 4095 / 320);
    out[2] = !(p->cx || p->cy)
                 ? 0x7ff7ff
                 : ((2048 + p->cy * 0x5d0 / 1000) << 12) | (2048 + p->cx * 0x5d0 / 1000);
    unsigned x = stick(128 + (p->rx + p->ry) * 89803 / 1000000);
    unsigned y = stick(128 + (p->ry - p->rx) * 89803 / 1000000);
    out[3] = (y << 24) | (x << 16) | ((p->keys & 0x1000) ? 0x400 : 0) |
             ((p->keys & 0x2000) ? 0x200 : 0) | 0x81;
}

static int play(const uint8_t *body, size_t n) {
    // Validate the whole tape before applying its first frame.
    if (!n || n % sizeof(Pad) || n > 256 * sizeof(Pad))
        return INVALID;
    Pad p;
    uint32_t duration = 0;
    for (size_t i = 0; i < n; i += sizeof(Pad)) {
        memcpy(&p, body + i, sizeof p);
        duration += p.ms;
        if (!valid_pad(&p) || (p.ms == 0) != (i + sizeof p == n) || duration > 15000)
            return INVALID;
    }
    holding = false;
    for (size_t i = 0; i < n; i += sizeof(Pad)) {
        memcpy(&p, body + i, sizeof p);
        if (!m3_alive()) {
            neutral();
            return CANCELLED;
        }
        int result = platform_input(&p);
        if (result) {
            neutral();
            return result;
        }
        uint32_t start = platform_ms();
        while (true) {
            uint32_t elapsed = platform_ms() - start;
            if (elapsed >= p.ms)
                break;
            uint32_t remaining = p.ms - elapsed;
            if (!ready() || net_poll(peer, false, remaining > 15 ? 15 : remaining)) {
                neutral();
                return CANCELLED;
            }
        }
    }
    Pad idle = M3_NEUTRAL;
    holding = memcmp(&p, &idle, sizeof p) != 0;
    return OK;
}

static int dispatch(uint8_t op, uint8_t *p, size_t n) {
    if (op >= 64 || !(platform_ops & M3_BIT(op)))
        return UNSUPPORTED;
    uint8_t need =
        (op <= CAPTURE || op == SYSTEM || op == PACKED) ? OBSERVER
        : (op == INPUT || op == TITLES || op == LAUNCH || op == CLOSE || op == TITLE_DETAIL ||
           op == SIM_TRACE || op == CATALOG)
            ? PLAYER
        : ((op >= ADOPT && op <= SAVE_RESTORE) || op == UNINSTALL || op == REBOOT || op == SHUTDOWN)
            ? ADMIN
            : DEVELOPER;
    if (m3_role < need)
        return DENIED;
    if ((op <= CAPTURE || op == PACKED) && n)
        return INVALID;
    if (op == PING)
        return OK;
    if (op == INPUT)
        return play(p, n);
    if (op == STATUS || op == CAPTURE || op == PACKED) {
        Status status = {0};
        int rc = platform_status(&status);
        if (rc)
            return rc;
        if (!m3_more(&status, sizeof status))
            return IO_ERROR;
        if (op == STATUS)
            return OK;
        uint8_t *pixels = NULL;
        rc = platform_frame(&pixels);
        if (rc)
            return rc;
        for (size_t i = 0; i < M3_FRAME;) {
            size_t left = M3_FRAME - i;
            size_t count = left < M3_DATA ? left : M3_DATA;
            const uint8_t *part = pixels + i;
            if (op == PACKED) {
                size_t used;
                count = m3_pack_rgb(m3_block, part, left, &used);
                part = m3_block;
                i += used;
            } else
                i += count;
            if (!m3_more(part, count)) {
                rc = IO_ERROR;
                break;
            }
        }
        platform_frame_free(pixels);
        return rc;
    }
    if (op >= LIST && op <= REMOVE)
        return m3_storage(op, p, n);
    if (op == SAVE_EXPORT || op == SAVE_RESTORE) {
        int rc = save_command(op, p, n);
        if (op == SAVE_RESTORE)
            m3_abort();
        return rc;
    }
    if (op == CATALOG || (op >= TITLE_DETAIL && op <= MANAGE) || (op >= TITLES && op <= UNINSTALL))
        return m3_titles(op, p, n);
    if (op == REBOOT || op == SHUTDOWN) {
        if (n != 4 || memcmp(p, "YES!", 4))
            return UNSAFE;
        power = op;
        return OK;
    }
    return platform_command(op, p, n);
}

void m3_serve(int fd, const Credentials *keys) {
    peer = fd;
    power = 0;
    failed = false;
    if (handshake(keys)) {
        while (ready()) {
            uint16_t n = receive_record();
            if (!n)
                break;
            m3_native = 0;
            progress = m3_data[2] == PROGRESS;
            if (progress)
                last_progress = platform_ms();
            uint8_t *request = m3_data + 2 + progress;
            int result = n <= progress || request[0] == PROGRESS
                             ? INVALID
                             : dispatch(request[0], request + 1, n - 1 - progress);
            if (holding)
                lease = platform_ms() + 2500;
            if (!send_record(result, &m3_native, result ? 4 : 0)) {
                power = 0;
                break;
            }
            if (power)
                break;
        }
    }
    neutral();
    m3_abort();
    m3_role = 255;
    crypto_wipe(tx, sizeof tx);
    crypto_wipe(rx, sizeof rx);
    crypto_wipe(m3_data, sizeof m3_data);
    if (power)
        platform_power(power);
}
