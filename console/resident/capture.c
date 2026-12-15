#include "m3_resident.h"
#include "pixels.h"
#include "draw.h"
#include "menu.h"

#define FRAME_BYTES ((M3_FRAME + 0xfff) & ~0xfff)

static bool sample(u8 *dest, bool top) {
    u32 width;
    bool stereo;
    Draw_GetCurrentScreenInfo(&width, &stereo, top);
    u32 format = (top ? GPU_FB_TOP_FMT : GPU_FB_BOTTOM_FMT) & 7;
    u32 stride = top ? GPU_FB_TOP_STRIDE : GPU_FB_BOTTOM_STRIDE;
    // Top and bottom can swap independently. Capture the displayed left eye.
    u32 pa = top ? ((GPU_FB_TOP_SEL & 1) ? GPU_FB_TOP_LEFT_ADDR_2 : GPU_FB_TOP_LEFT_ADDR_1)
                 : ((GPU_FB_BOTTOM_SEL & 1) ? GPU_FB_BOTTOM_ADDR_2 : GPU_FB_BOTTOM_ADDR_1);
    u32 end;
    if (pa >= 0x18000000 && pa < 0x18600000)
        end = 0x18600000; // VRAM
    else if (pa >= 0x20000000 && pa < 0x30000000)
        end = 0x30000000; // New 3DS FCRAM
    else
        return false;
    return m3_pixels(dest, PA_PTR(pa), end - pa, top ? 400 : 320, format, stride,
                     width == 800 ? 2 : 1);
}

void platform_frame_free(uint8_t *frame) {
    u32 tmp;
    svcControlMemory(&tmp, (u32)frame, 0, FRAME_BYTES, MEMOP_FREE, MEMPERM_DONTCARE);
}

int platform_frame(uint8_t **frame) {
    // Keep the snapshot independent of the overlay cache. Never freeze the game on network I/O.
    u32 addr = 0;
    Result res = svcControlMemoryEx(&addr, 0x0c000000, 0, FRAME_BYTES,
                                    MEMOP_ALLOC | MEMOP_REGION_SYSTEM, MEMPERM_READWRITE, true);
    if (R_FAILED(res))
        return m3_result(res);
    u8 *out = (u8 *)addr;
    if (!platform_ready() || !sample(out, true) || !sample(out + 400 * 240 * 3, false) ||
        !platform_ready()) {
        platform_frame_free(out);
        return BUSY;
    }
    *frame = out;
    return OK;
}
