#include "store.h"
#include <unistd.h>
#include <stdio.h>

const uint64_t platform_ops = M3_OPS(PING, INPUT) | M3_OPS(LIST, REMOVE) |
                              M3_OPS(TITLES, UNINSTALL) | M3_OPS(REBOOT, PACKED) |
                              M3_BIT(SIM_TRACE) | M3_BIT(PROGRESS);
const uint8_t platform_id = SIMULATOR;
static uint32_t foreground = 0x101;
static uint64_t running;
static Pad pad = {.x = -1, .y = -1};
static uint8_t image[M3_FRAME];
static uint32_t counter;
static struct {
    uint32_t tick;
    Pad pad;
    uint32_t words[4];
} events[256];
static size_t used;
bool platform_ready(void) {
    return access(".offline", F_OK) != 0;
}

int platform_status(Status *s) {
    s->title = running;
    s->pid = running ? 54 : 0;
    s->applet = foreground;
    s->uptime_ms = platform_ms();
    s->battery = 5;
    s->battery_mv = 4150;
    s->media = 1;
    s->model = 4;
    s->flags = 1;
    return OK;
}
static void rect(uint8_t *img, int w, int x, int y, int width, int height, uint32_t rgb) {
    for (int i = 0; i < height; i++)
        for (int j = 0; j < width; j++) {
            if (x + j < 0 || y + i < 0 || x + j >= w || y + i >= 240)
                continue;
            uint8_t *pixel = img + 3 * ((y + i) * w + x + j);
            pixel[0] = rgb >> 16;
            pixel[1] = rgb >> 8;
            pixel[2] = rgb;
        }
}
int platform_frame(uint8_t **frame) {
    uint8_t *bottom = image + 400 * 240 * 3;
    rect(image, 400, 0, 0, 400, 240, foreground == 0x101 ? 0x12233a : 0x433472);
    rect(bottom, 320, 0, 0, 320, 240, 0x133538);
    for (int i = 0; i < 12; i++) {
        rect(image, 400, 28 + 58 * (i % 6), 42 + 58 * (i / 6), 52, 52,
             (counter % 12) == (unsigned)i ? 0x57e5b0 : 0x365471);
        rect(bottom, 320, 16 + 48 * (i % 6), 22 + 48 * (i / 6), 40, 40,
             (pad.keys & (1 << i)) ? 0xffb94c : 0x377173);
    }
    rect(image, 400, 18, 198, 1 + (counter % 364), 6, 0xffcd6d);
    rect(bottom, 320, 75 + pad.cx / 20, 168 - pad.cy / 20, 16, 16, 0x57e5b0);
    rect(bottom, 320, 226 + pad.rx / 20, 168 - pad.ry / 20, 16, 16, 0xffcd6d);
    if (pad.x >= 0)
        rect(bottom, 320, pad.x - 4, pad.y - 4, 9, 9, 0xffffff);
    *frame = image;
    return OK;
}
int platform_input(const Pad *p) {
    if ((p->keys & ~pad.keys) || (p->x >= 0 && pad.x < 0))
        counter++;
    if (p->keys & ~pad.keys & 0x4000) {
        if (foreground == 0x101 && running)
            foreground = 0x300;
        else
            foreground = 0x101;
    }
    if (used == 256) {
        memmove(events, events + 1, 255 * sizeof events[0]);
        used--;
    }
    events[used].tick = platform_ms();
    events[used].pad = pad = *p;
    m3_pack_pad(p, events[used].words);
    used++;
    return OK;
}
void platform_release(void) {
    Pad idle = M3_NEUTRAL;
    if (memcmp(&idle, &pad, sizeof pad))
        platform_input(&idle);
}

int platform_command(uint8_t op, uint8_t *p, size_t n) {
    if (op == CRASH_LIST && !n)
        return disk_list(".dumps");
    if (op == CRASH_READ) {
        char name[M3_PATH], path[48] = ".dumps/";
        if (n <= 8 || !m3_name(p + 8, n - 8, name, false) || !dump_name(name))
            return INVALID;
        strcat(path, name);
        File file;
        uint64_t size;
        int rc = disk_open(&file, path, false, &size);
        if (rc)
            return rc;
        rc = dump_read(file, size, get64(p));
        disk_close(file);
        return rc;
    }
    if (op == SYSTEM && !n)
        return m3_more(m3_zero, 12) ? OK : IO_ERROR;
    if (op != SIM_TRACE || n)
        return INVALID;
    for (size_t i = 0; i < used; i++)
        if (!m3_more(&events[i], sizeof events[i]))
            return IO_ERROR;
    used = 0;
    return OK;
}
void platform_power(uint8_t op) {
    foreground = 0x101;
    counter = running = 0;
    if (op == SHUTDOWN)
        _exit(0);
}

#include "titles.h"
static Title titles[32] = {
    {.title = 0x000400000f70aa00ULL, .size = 98304, .version = 1, .media = 1}};
static uint8_t labels[32][12][512];
bool title_label(uint64_t id, unsigned language, uint8_t *out) {
    for (int i = 0; i < 32; i++)
        if (titles[i].title == id && get32(labels[i][language])) {
            memcpy(out, labels[i][language], 512);
            return true;
        }
    return false;
}
int title_list(int language) {
    for (int i = 0; i < 32; i++)
        if (titles[i].title && !m3_title_row(&titles[i], language))
            return IO_ERROR;
    return OK;
}
int title_info(uint64_t id, Title *out) {
    for (int i = 0; i < 32; i++)
        if (titles[i].title == id) {
            *out = titles[i];
            return OK;
        }
    return MISSING;
}
int title_launch(uint64_t id) {
    if (running)
        return BUSY;
    running = id;
    foreground = 0x300;
    return OK;
}
int title_close(uint64_t id) {
    if (running != id)
        return CONFLICT;
    running = 0;
    foreground = 0x101;
    return OK;
}
int title_run(const char *path) {
    (void)path;
    uint64_t host = 0x000400000d921e00ULL;
    int rc = title_launch(host);
    if (!rc && !m3_more(&host, sizeof host))
        return IO_ERROR;
    return rc;
}
int sim_save_create(uint64_t id, uint32_t size);
void sim_save_path(char dst[24], uint64_t id);
static char products[32][16] = {"CTR-P-SIMU"};
int title_product(uint64_t id, char code[16]) {
    for (int i = 0; i < 32; i++) {
        if (titles[i].title == id) {
            memcpy(code, products[i], 16);
            return OK;
        }
    }
    return MISSING;
}
int title_install(File f, uint32_t length, Title *info, bool update, uint32_t save_bytes,
                  const char product[16], const uint8_t expected[32]) {
    uint8_t actual[32];
    int rc = m3_stream_file(f, 0, length, actual);
    if (rc || crypto_verify32(actual, expected))
        return rc ? rc : INTEGRITY;
    if (!access(".fail-install", F_OK))
        return IO_ERROR;

    for (int i = 0; i < 32; i++)
        if (titles[i].title == (update ? info->title : 0)) {
            if (!update && save_bytes && sim_save_create(info->title, save_bytes))
                return IO_ERROR;
            titles[i] = *info;
            memcpy(products[i], product, 16);
            // The simulator can read labels from CIA Meta. It never runs guest code.
            uint32_t meta, magic;
            memset(labels[i], 0, sizeof labels[i]);
            if (length >= 0x3ac0 && !disk_read(f, 20, &meta, 4) && meta == 0x3ac0 &&
                !disk_read(f, length - 0x36c0, &magic, 4) && magic == 0x48444d53)
                disk_read(f, length - 0x36c0 + 8, labels[i], sizeof labels[i]);
            return OK;
        }
    return NO_SPACE;
}
int title_remove(uint64_t id) {
    for (int i = 0; i < 32; i++)
        if (titles[i].title == id) {
            if (!access(".fail-uninstall", F_OK))
                return IO_ERROR;
            char from[24], to[56];
            sim_save_path(from, id);
            snprintf(to, sizeof to, ".removed-%08x%s", platform_ms(), from);
            if (!access(from, F_OK) && rename(from, to))
                return IO_ERROR;
            titles[i].title = 0;
            return OK;
        }
    return MISSING;
}
void platform_frame_free(uint8_t *frame) {
    (void)frame;
}
