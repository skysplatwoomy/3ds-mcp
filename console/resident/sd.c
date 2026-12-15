#include "m3_resident.h"
#include "store.h"
#include "m3_release.h"

#define CRASH_DIR "/luma/dumps/arm11"
static FS_Archive sd;

static FS_Path ascii_path(const char *p) {
    return fsMakePath(PATH_ASCII, p);
}

static FS_Path under(char *buf, const char *root, const char *path) {
    strcpy(buf, root);
    if (*path) {
        strcat(buf, "/");
        strcat(buf, path);
    }
    return ascii_path(buf);
}

static int open_path(File *file, FS_Path path, bool create, uint64_t *size) {
    if (create) {
        Result rc = FSUSER_CreateFile(sd, path, 0, 0);
        if (R_FAILED(rc))
            return m3_result(rc);
    }
    Handle handle;
    Result rc = FSUSER_OpenFile(&handle, sd, path, create ? FS_OPEN_WRITE : FS_OPEN_READ, 0);
    if (R_FAILED(rc))
        return m3_result(rc);
    *file = handle;
    *size = 0;
    if (!create)
        rc = FSFILE_GetSize(handle, size);
    if (R_FAILED(rc))
        FSFILE_Close(handle);
    return m3_result(rc);
}
int disk_open(File *file, const char *path, bool create, uint64_t *size) {
    char buf[256];
    return open_path(file, under(buf, M3_ROOT, path), create, size);
}
int disk_close(File f) {
    return m3_result(FSFILE_Close(f));
}
int disk_read(File f, uint32_t offset, void *buf, uint32_t size) {
    u32 got = 0;
    int rc = m3_result(FSFILE_Read(f, &got, offset, buf, size));
    return rc ? rc : got == size ? OK : IO_ERROR;
}
int disk_write(File f, uint32_t offset, const void *buf, uint32_t size) {
    u32 sent = 0;
    int rc = m3_result(FSFILE_Write(f, &sent, offset, buf, size, FS_WRITE_FLUSH));
    return rc ? rc : sent == size ? OK : IO_ERROR;
}
int disk_space(uint64_t *bytes) {
    FS_ArchiveResource stat;
    Result r = FSUSER_GetSdmcArchiveResource(&stat);
    if (R_SUCCEEDED(r))
        *bytes = (u64)stat.clusterSize * stat.freeClusters;
    return m3_result(r);
}

static bool exact_file(const char *path, void *out, u32 length) {
    File file;
    u64 size;
    if (open_path(&file, ascii_path(path), false, &size))
        return false;
    bool ok = size == length && !disk_read(file, 0, out, length);
    disk_close(file);
    return ok;
}
bool m3_sd_open(Credentials *keys) {
    if (R_FAILED(FSUSER_OpenArchive(&sd, ARCHIVE_SDMC, fsMakePath(PATH_EMPTY, ""))))
        return false;
    u8 enabled;
    if (exact_file(M3_PRIVATE "/enabled", &enabled, 1) && enabled == 1 &&
        exact_file(M3_PRIVATE "/peers.bin", keys, sizeof *keys)) {
        for (int i = 0; i < 4; i++)
            if (crypto_verify16(keys->key[i], m3_zero))
                return true;
    }
    m3_sd_close();
    return false;
}
void m3_sd_close(void) {
    FSUSER_CloseArchive(sd);
}

int disk_mkdir(const char *path) {
    char buf[256];
    return m3_result(FSUSER_CreateDirectory(sd, under(buf, M3_ROOT, path), 0));
}
int disk_rename(const char *from, const char *to) {
    char a[256], b[256];
    return m3_result(FSUSER_RenameFile(sd, under(a, M3_ROOT, from), sd, under(b, M3_ROOT, to)));
}
int disk_delete(const char *path) {
    char buf[256];
    return m3_result(FSUSER_DeleteFile(sd, under(buf, M3_ROOT, path)));
}

static int list(FS_Path path, bool dumps) {
    Handle dir;
    int rc = m3_result(FSUSER_OpenDirectory(&dir, sd, path));
    if (rc)
        return rc;
    for (;;) {
        FS_DirectoryEntry entry;
        u32 count;
        rc = m3_result(FSDIR_Read(dir, &count, 1, &entry));
        if (rc || !count)
            break;
        char name[M3_PATH];
        unsigned j = 0;
        while (j < sizeof(name) - 1 && entry.name[j] && entry.name[j] < 128) {
            name[j] = entry.name[j];
            j++;
        }
        if (entry.name[j])
            continue;
        name[j] = 0;
        if (dumps && !dump_name(name))
            continue;
        rc = m3_entry(name, (entry.attributes & FS_ATTRIBUTE_DIRECTORY) != 0, entry.fileSize);
        if (rc)
            break;
    }
    FSDIR_Close(dir);
    return rc;
}
int disk_list(const char *path) {
    char buf[256];
    return list(under(buf, M3_ROOT, path), false);
}
int platform_command(uint8_t op, uint8_t *p, size_t n) {
    if (op == SYSTEM && !n) {
        uint32_t profile[] = {M3_LUMA_VERSION, M3_LUMA_COMMIT, M3_LUMA_FORMAT};
        return m3_more(profile, sizeof profile) ? OK : IO_ERROR;
    }
    if (op == CRASH_LIST && !n)
        return list(ascii_path(CRASH_DIR), true);
    char name[M3_PATH], buf[256];
    if (op != CRASH_READ || n <= 8 || !m3_name(p + 8, n - 8, name, false) || !dump_name(name))
        return INVALID;
    File file;
    u64 size;
    int rc = open_path(&file, under(buf, CRASH_DIR, name), false, &size);
    if (rc)
        return rc;
    rc = dump_read(file, size, get64(p));
    disk_close(file);
    return rc;
}
