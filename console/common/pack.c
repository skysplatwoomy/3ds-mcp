// SPDX-License-Identifier: GPL-3.0-or-later
#include "store.h"

// RGB runs up to 255 pixels. Fall back to raw pixels on busy scenes.
// The output can never exceed the space for raw pixels plus one tag.
size_t m3_pack_rgb(uint8_t *out, const uint8_t *rgb, size_t bytes, size_t *consumed) {
    size_t packed = 1, i = 0;
    while (i < bytes && packed + 4 <= M3_DATA) {
        size_t start = i;
        unsigned run = 1;
        i += 3;
        while (i < bytes && run < 255 && !memcmp(rgb + i, rgb + start, 3)) {
            run++;
            i += 3;
        }
        out[packed++] = run;
        memcpy(out + packed, rgb + start, 3);
        packed += 3;
    }
    if (packed > i) {
        i = bytes < M3_DATA - 1 ? bytes : M3_DATA - 1;
        out[0] = 0;
        memcpy(out + 1, rgb, i);
        packed = i + 1;
    } else
        out[0] = 1;
    *consumed = i;
    return packed;
}
