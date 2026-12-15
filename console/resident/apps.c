#include "m3_resident.h"
#include "titles.h"
#include "luma_shared_config.h"

static Title make_title(const AM_TitleInfo *info) {
    return (Title){info->titleID, info->size, info->version, MEDIATYPE_SD, 0};
}
// A failed query is not evidence that installation is safe. In particular,
// AM errors for a missing entry do not all have RS_NOTFOUND.
static int sd_ids(u32 *count) {
    Result r = AM_GetTitleCount(MEDIATYPE_SD, count);
    if (R_FAILED(r)) {
        m3_native = r;
        return PLATFORM;
    }
    if (*count > M3_BLOCK / 8)
        return TOO_LARGE;
    if (*count)
        r = AM_GetTitleList(count, MEDIATYPE_SD, *count, (u64 *)m3_block);
    if (R_FAILED(r)) {
        m3_native = r;
        return PLATFORM;
    }
    return OK;
}

int title_info(uint64_t id, Title *out) {
    Result rc = amInit();
    if (R_FAILED(rc)) {
        m3_native = rc;
        return PLATFORM;
    }
    AM_TitleInfo info = {0};
    rc = AM_GetTitleInfo(MEDIATYPE_SD, 1, &id, &info);
    int result = OK;
    if (R_FAILED(rc) || info.titleID != id) {
        m3_native = rc;
        u32 count = 0;
        result = sd_ids(&count);
        if (!result) {
            result = MISSING;
            for (u32 i = 0; i < count; i++)
                if (((u64 *)m3_block)[i] == id)
                    result = UNSAFE;
        }
    } else
        *out = make_title(&info);
    amExit();
    return result;
}

// Read a single language block of the installed ExeFS icon. Metadata is
// optional and never used for identity, save checks or authorization.
bool title_label(uint64_t id, unsigned language, uint8_t *out) {
    static const u32 icon[] = {0, 0, 2, 0x6e6f6369, 0};
    u32 desc[] = {(u32)id, (u32)(id >> 32), MEDIATYPE_SD, 0};
    Handle file;
    FS_Path archive = {PATH_BINARY, sizeof desc, desc}, path = {PATH_BINARY, sizeof icon, icon};
    if (R_FAILED(FSUSER_OpenFileDirectly(&file, ARCHIVE_SAVEDATA_AND_CONTENT, archive, path,
                                         FS_OPEN_READ, 0)))
        return false;
    u32 magic;
    bool ok = !disk_read(file, 0, &magic, 4) && magic == 0x48444d53 &&
              !disk_read(file, 8 + language * 512, out, 512);
    disk_close(file);
    return ok;
}

int title_list(int language) {
    Result rc = amInit();
    if (R_FAILED(rc))
        return m3_result(rc);
    u32 count = 0;
    u64 *ids = (u64 *)m3_block;
    int result = sd_ids(&count);
    if (result) {
        amExit();
        return result;
    }
    for (u32 i = 0; R_SUCCEEDED(rc) && i < count; i += 32) {
        AM_TitleInfo entries[32];
        u32 batch = count - i > 32 ? 32 : count - i;
        rc = AM_GetTitleInfo(MEDIATYPE_SD, batch, ids + i, entries);
        for (u32 j = 0; R_SUCCEEDED(rc) && j < batch; j++) {
            if ((entries[j].titleID >> 32) != 0x40000)
                continue;
            Title info = make_title(entries + j);
            if (!m3_title_row(&info, language)) {
                amExit();
                return IO_ERROR;
            }
        }
    }
    amExit();
    return m3_result(rc);
}

static int idle(void) {
    uint64_t id;
    uint32_t pid;
    uint8_t media;
    NS_APPID foreground = 0;
    if (m3_application(&id, &pid, &media) || id ||
        R_FAILED(APT_GetAppletManInfo(APTPOS_NONE, NULL, NULL, NULL, &foreground)) ||
        foreground != APPID_HOMEMENU)
        return BUSY;
    return OK;
}

int title_launch(uint64_t id) {
    if (idle())
        return BUSY;
    u8 param[0x300] = {0}, hmac[0x20] = {0};
    Result r = APT_PrepareToDoApplicationJump(0, id, MEDIATYPE_SD);
    if (R_SUCCEEDED(r))
        r = APT_DoApplicationJump(param, sizeof param, hmac);
    return m3_result(r);
}

int title_close(uint64_t id) {
    uint64_t running;
    uint32_t pid;
    uint8_t media;
    if (m3_application(&running, &pid, &media) || id != running || media != MEDIATYPE_SD)
        return CONFLICT;
    return m3_result(PMAPP_TerminateTitle(id, 3000000000LL));
}

static Result hbset(Handle port, u32 cmd, const void *data, u32 size) {
    u32 *ipc = getThreadCommandBuffer();
    ipc[0] = IPC_MakeHeader(cmd, 0, 2);
    ipc[1] = IPC_Desc_StaticBuffer(size, cmd - 2);
    ipc[2] = (u32)data;
    Result r = svcSendSyncRequest(port);
    return R_FAILED(r) ? r : (Result)ipc[1];
}
int title_run(const char *path) {
    if (idle())
        return BUSY;
    u64 host = Luma_SharedConfig->hbldr_3dsx_tid;
    if ((host >> 32) != 0x40000 || host == M3_MANAGER || !Luma_SharedConfig->use_hbldr)
        return UNSAFE;
    Title info;
    int rc = title_info(host, &info);
    if (rc)
        return rc;
    Handle port;
    Result r = svcConnectToPort(&port, "hb:ldr");
    if (R_FAILED(r))
        return m3_result(r);
    // The supported Luma loader copies the full argv block. Supply the exact fixed size.
    u32 args[0x400 / 4] = {1};
    char *arg0 = (char *)(args + 1);
    strcpy(arg0, "sdmc:" M3_ROOT "/");
    strcat(arg0, path);
    r = hbset(port, 3, args, sizeof args);
    if (R_SUCCEEDED(r))
        r = hbset(port, 2, arg0 + 5, strlen(arg0 + 5) + 1);
    rc = R_FAILED(r) ? m3_result(r) : title_launch(host);
    if (rc)
        hbset(port, 2, "", 1);
    svcCloseHandle(port);
    if (!rc && !m3_more(&host, sizeof host))
        return IO_ERROR;
    return rc;
}

int title_install(File f, uint32_t length, Title *info, bool update, uint32_t save_bytes,
                  const char product[16], const uint8_t expected[32]) {
    (void)save_bytes;
    (void)product;
    Result r = amInit();
    if (R_FAILED(r))
        return m3_result(r);
    AM_TitleInfo cia = {0};
    u64 required = 0, free = 0;
    r = AM_GetCiaFileInfo(MEDIATYPE_SD, &cia, f);
    if (R_SUCCEEDED(r))
        r = AM_GetCiaRequiredSpace(&required, MEDIATYPE_SD, f);
    int rc = m3_result(r);
    if (!rc && (cia.titleID != info->title || cia.version != info->version))
        rc = UNSAFE;
    if (!rc)
        rc = disk_space(&free);
    if (!rc && free < required)
        rc = NO_SPACE;
    if (!rc && !m3_alive())
        rc = CANCELLED;
    Handle dst;
    if (!rc)
        rc = m3_result(update ? AM_StartCiaInstallOverwrite(&dst, MEDIATYPE_SD)
                              : AM_StartCiaInstall(MEDIATYPE_SD, &dst));
    if (!rc) {
        // Bind the AM stream to the bytes approved before opening the install
        // handle, even if a different SD writer changes the staged file.
        crypto_blake2b_ctx hash;
        crypto_blake2b_init(&hash, 32);
        for (u32 off = 0; off < length;) {
            u32 n = length - off > M3_BLOCK ? M3_BLOCK : length - off;
            if (!m3_alive()) {
                rc = CANCELLED;
                break;
            }
            rc = disk_read(f, off, m3_block, n);
            if (!rc) {
                crypto_blake2b_update(&hash, m3_block, n);
                rc = disk_write(dst, off, m3_block, n);
            }
            if (rc)
                break;
            off += n;
        }
        uint8_t sent[32];
        crypto_blake2b_final(&hash, sent);
        if (!rc && crypto_verify32(sent, expected))
            rc = INTEGRITY;
        // A launch or disconnect during a slow SD write must cancel the stream.
        uint64_t active;
        uint32_t pid;
        uint8_t media;
        if (!rc && (m3_application(&active, &pid, &media) || active == info->title))
            rc = BUSY;
        if (!rc && !m3_alive())
            rc = CANCELLED;
        if (rc)
            AM_CancelCIAInstall(dst);
        else
            rc = m3_result(AM_FinishCiaInstall(dst));
    }
    amExit();
    return rc;
}

int title_remove(uint64_t id) {
    Result r = amInit();
    if (R_FAILED(r))
        return m3_result(r);
    r = AM_DeleteUserTitle(MEDIATYPE_SD, id);
    amExit();
    return m3_result(r);
}

int title_product(uint64_t id, char code[16]) {
    Result r = amInit();
    if (R_FAILED(r))
        return m3_result(r);
    r = AM_GetTitleProductCode(MEDIATYPE_SD, id, code);
    amExit();
    return m3_result(r);
}
