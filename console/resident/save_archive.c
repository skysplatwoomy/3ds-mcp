// SPDX-License-Identifier: GPL-3.0-or-later
#include "m3_resident.h"
#include "saves.h"

static FS_Archive archive;
static char path[M3_PATH + 1];

int save_open(uint64_t id, SaveHeader *h) {
    archive = 0;
    u32 desc[] = {MEDIATYPE_SD, (u32)id, (u32)(id >> 32)};
    FS_Path user = {PATH_BINARY, sizeof desc, desc};
    bool exists = false;
    Result secure = FSUSER_GetSaveDataSecureValue(&exists, NULL, SECUREVALUE_SLOT_SD,
                                                  (id >> 8) & 0xfffff, id & 0xff);
    if (R_FAILED(secure))
        h->flags |= SAVE_UNCERTAIN;
    else if (exists)
        h->flags |= SAVE_SECURE;
    Result r = FSUSER_OpenArchive(&archive, ARCHIVE_USER_SAVEDATA, user);
    if (R_FAILED(r)) {
        archive = 0;
        // Only explicit FS path absence is empty. Unformatted, locked, corrupt
        // and permission failures cannot safely authorize an overwrite.
        if ((u32)r == 0xc8804478 || (u32)r == 0xc92044fa)
            return OK;
        m3_native = r;
        return UNSAFE;
    }
    h->flags |= SAVE_PRESENT;
    u32 capacity = 0;
    r = FSUSER_GetFormatInfo(&capacity, NULL, NULL, NULL, ARCHIVE_USER_SAVEDATA, user);
    if (R_FAILED(r) || !capacity)
        h->flags |= SAVE_UNCERTAIN;
    h->capacity = capacity;
    return OK;
}

int save_close(bool commit) {
    if (!archive)
        return OK;
    Result r =
        commit ? FSUSER_ControlArchive(archive, ARCHIVE_ACTION_COMMIT_SAVE_DATA, NULL, 0, NULL, 0)
               : 0;
    Result close = FSUSER_CloseArchive(archive);
    archive = 0;
    return m3_result(R_FAILED(r) ? r : close);
}

static int visit(size_t prefix, unsigned depth, bool write) {
    if (depth > 8)
        return TOO_LARGE;
    Handle dir;
    int rc = m3_result(FSUSER_OpenDirectory(&dir, archive, fsMakePath(PATH_ASCII, path)));
    if (rc)
        return rc;
    // The entry can be reused across recursion once its name is copied.
    static FS_DirectoryEntry e;
    for (;;) {
        u32 count;
        rc = m3_result(FSDIR_Read(dir, &count, 1, &e));
        if (rc || !count)
            break;
        size_t pos = prefix;
        if (pos != 1) {
            if (pos + 2 >= sizeof path) {
                rc = UNSAFE;
                break;
            }
            path[pos++] = '/';
        }
        size_t j = 0;
        while (pos < sizeof path - 1 && e.name[j] && e.name[j] < 128 && e.name[j] != '/')
            path[pos++] = e.name[j++];
        path[pos] = 0;
        if (e.name[j] || !m3_path_valid(path + 1, false)) {
            rc = UNSAFE;
            break;
        }
        if (e.attributes & FS_ATTRIBUTE_DIRECTORY) {
            rc = save_entry(path + 1, true, 0, 0);
            if (!rc)
                rc = visit(pos, depth + 1, write);
        } else {
            Handle file;
            rc = m3_result(FSUSER_OpenFile(&file, archive, fsMakePath(PATH_ASCII, path),
                                           write ? FS_OPEN_WRITE : FS_OPEN_READ, 0));
            if (!rc) {
                rc = save_entry(path + 1, false, file, e.fileSize);
                int closed = disk_close(file);
                if (!rc)
                    rc = closed;
            }
        }
        if (rc)
            break;
    }
    FSDIR_Close(dir);
    return rc;
}

int save_each(bool write) {
    strcpy(path, "/");
    return visit(1, 0, write);
}
