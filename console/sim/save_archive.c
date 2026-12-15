#define _POSIX_C_SOURCE 200809L
#include "saves.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>

static int root = -1;
static uint32_t capacity;
static char path[M3_PATH];

void sim_save_path(char dst[24], uint64_t id) {
    memcpy(dst, ".save-", 6);
    m3_hex(dst + 6, id);
}
int sim_save_create(uint64_t id, uint32_t size) {
    if (!size)
        return OK;
    char name[24];
    sim_save_path(name, id);
    if (mkdir(name, 0700))
        return IO_ERROR;
    int dir = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    if (dir < 0)
        return IO_ERROR;
    int f = openat(dir, ".capacity", O_WRONLY | O_CREAT | O_EXCL, 0600);
    int rc = f < 0 || write(f, &size, 4) != 4 ? IO_ERROR : OK;
    if (f >= 0)
        close(f);
    close(dir);
    return rc;
}

int save_open(uint64_t id, SaveHeader *h) {
    char dir[24];
    sim_save_path(dir, id);
    root = open(dir, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    if (root < 0)
        return errno == ENOENT ? OK : UNSAFE;
    h->flags = SAVE_PRESENT;
    int fd = openat(root, ".capacity", O_RDONLY | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0 || read(fd, &capacity, 4) != 4 || !capacity)
        h->flags |= SAVE_UNCERTAIN;
    else
        h->capacity = capacity;
    if (fd >= 0)
        close(fd);
    if (!faccessat(root, ".secure", F_OK, 0))
        h->flags |= SAVE_SECURE;
    return OK;
}
int save_close(bool commit) {
    (void)commit;
    if (root >= 0)
        close(root);
    root = -1;
    return OK;
}

static int visit(int parent, size_t prefix, unsigned depth, bool write) {
    if (depth > 8)
        return TOO_LARGE;
    DIR *d = fdopendir(dup(parent));
    if (!d)
        return IO_ERROR;
    struct dirent *e;
    int rc = OK;
    while ((e = readdir(d))) {
        char *n = e->d_name;
        if (!strcmp(n, ".") || !strcmp(n, "..") ||
            (!depth && (!strcmp(n, ".capacity") || !strcmp(n, ".secure"))))
            continue;
        size_t pos = prefix;
        if (pos)
            path[pos++] = '/';
        if (strlen(n) + pos >= sizeof path || !m3_path_valid(n, false)) {
            rc = UNSAFE;
            break;
        }
        strcpy(path + pos, n);
        struct stat st;
        if (fstatat(parent, n, &st, AT_SYMLINK_NOFOLLOW)) {
            rc = IO_ERROR;
            break;
        }
        if (S_ISDIR(st.st_mode)) {
            int fd = openat(parent, n, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
            if (fd < 0) {
                rc = IO_ERROR;
                break;
            }
            rc = save_entry(path, true, 0, 0);
            if (!rc)
                rc = visit(fd, strlen(path), depth + 1, write);
            close(fd);
        } else if (S_ISREG(st.st_mode) && st.st_nlink == 1) {
            int fd = openat(parent, n, O_NOFOLLOW | O_NONBLOCK | (write ? O_WRONLY : O_RDONLY));
            if (fd < 0) {
                rc = IO_ERROR;
                break;
            }
            rc = save_entry(path, false, fd, st.st_size);
            close(fd);
        } else
            rc = UNSAFE;
        if (rc)
            break;
    }
    closedir(d);
    return rc;
}
int save_each(bool write) {
    return visit(root, 0, 0, write);
}
