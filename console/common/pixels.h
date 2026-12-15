#pragma once
#include "m3.h"
// PICA framebuffers are column-major with the first pixel at bottom left.
static inline bool m3_pixels(uint8_t *dst, const volatile uint8_t *src, size_t available,
                             unsigned width, unsigned format, unsigned stride, unsigned step) {
    static const uint8_t sizes[] = {4, 3, 2, 2, 2};
    if (format > 4 || (width != 320 && width != 400) || (step != 1 && step != 2))
        return false;
    unsigned size = sizes[format];
    if (stride < 240 * size || stride > 4096 ||
        available < (width * step - 1) * stride + 240 * size)
        return false;
    for (unsigned x = 0; x < width; x++) {
        const volatile uint8_t *p = src + x * stride * step;
        for (unsigned y = 0; y < 240; y++, p += size) {
            uint8_t *d = dst + 3 * ((239 - y) * width + x);
            if (format < 2) {
                d[0] = p[size - 1];
                d[1] = p[size - 2];
                d[2] = p[size - 3];
            } else {
                unsigned px = p[0] | (p[1] << 8);
                if (format == 4) {
                    d[0] = (px >> 12) * 17;
                    d[1] = ((px >> 8) & 15) * 17;
                    d[2] = ((px >> 4) & 15) * 17;
                } else {
                    unsigned r = px >> 11, g = (px >> 5) & 63, b = (px >> (format == 3)) & 31;
                    d[0] = (r << 3) | (r >> 2);
                    d[2] = (b << 3) | (b >> 2);
                    d[1] = format == 2 ? (g << 2) | (g >> 4) : ((g >> 1) << 3) | (g >> 3);
                }
            }
        }
    }
    return true;
}
