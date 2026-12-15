#define _POSIX_C_SOURCE 200809L
#include "store.h"
#include <arpa/inet.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <time.h>
#include <unistd.h>

int net_poll(int fd, bool write, unsigned ms) {
    struct pollfd p = {fd, write ? POLLOUT : POLLIN, 0};
    int rc = poll(&p, 1, ms);
    return rc <= 0 ? rc : (p.revents & p.events) ? 1 : -1;
}
int net_io(int fd, bool write, void *buf, unsigned len) {
    return write ? send(fd, buf, len, 0) : recv(fd, buf, len, 0);
}
uint32_t platform_ms(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000 + t.tv_nsec / 1000000;
}
bool platform_random(void *p, size_t n) {
    int fd = open("/dev/urandom", O_RDONLY);
    if (fd < 0)
        return false;
    bool ok = read(fd, p, n) == (ssize_t)n;
    close(fd);
    return ok;
}
static int err(void) {
    m3_native = errno;
    switch (errno) {
    case ENOENT:
        return MISSING;
    case EEXIST:
        return CONFLICT;
    case ENOSPC:
        return NO_SPACE;
    case ELOOP:
        return UNSAFE;
    default:
        return IO_ERROR;
    }
}

// Traverse relative to a private simulation directory, never through links.
static int parent(const char *path, const char **leaf) {
    int d = open(".", O_RDONLY | O_DIRECTORY);
    const char *end;
    while (d >= 0 && (end = strchr(path, '/'))) {
        char segment[M3_PATH];
        memcpy(segment, path, end - path);
        segment[end - path] = 0;
        int next = openat(d, segment, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
        close(d);
        d = next;
        path = end + 1;
    }
    *leaf = path;
    return d;
}
int disk_open(File *file, const char *path, bool create, uint64_t *size) {
    const char *leaf;
    int d = parent(path, &leaf);
    if (d < 0)
        return err();
    int fd = openat(
        d, leaf, O_NOFOLLOW | O_NONBLOCK | (create ? O_WRONLY | O_CREAT | O_EXCL : O_RDONLY), 0600);
    close(d);
    if (fd < 0)
        return err();
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1) {
        close(fd);
        return UNSAFE;
    }
    *file = fd;
    *size = st.st_size;
    return OK;
}
int disk_close(File f) {
    return close(f) ? err() : OK;
}
int disk_read(File f, uint32_t off, void *buf, uint32_t n) {
    return pread(f, buf, n, off) == n ? OK : IO_ERROR;
}
int disk_write(File f, uint32_t off, const void *buf, uint32_t n) {
    return pwrite(f, buf, n, off) == n ? OK : IO_ERROR;
}
int disk_list(const char *path) {
    const char *leaf;
    int d = parent(path, &leaf);
    if (d < 0)
        return err();
    int fd = openat(d, *leaf ? leaf : ".", O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    close(d);
    if (fd < 0)
        return err();
    DIR *dir = fdopendir(fd);
    if (!dir) {
        close(fd);
        return err();
    }
    int rc = OK;
    struct dirent *e;
    while ((e = readdir(dir))) {
        struct stat st;
        if (fstatat(fd, e->d_name, &st, AT_SYMLINK_NOFOLLOW)) {
            rc = err();
            break;
        }
        if (!S_ISDIR(st.st_mode) && !S_ISREG(st.st_mode))
            continue;
        rc = m3_entry(e->d_name, S_ISDIR(st.st_mode), st.st_size);
        if (rc)
            break;
    }
    closedir(dir);
    return rc;
}
int disk_mkdir(const char *path) {
    const char *leaf;
    int d = parent(path, &leaf);
    if (d < 0)
        return err();
    int rc = mkdirat(d, leaf, 0700) ? err() : OK;
    close(d);
    return rc;
}
int disk_delete(const char *path) {
    const char *leaf;
    int d = parent(path, &leaf);
    if (d < 0)
        return err();
    int rc = unlinkat(d, leaf, 0) ? err() : OK;
    close(d);
    return rc;
}
int disk_rename(const char *from, const char *to) {
    const char *a, *b;
    int src = parent(from, &a);
    if (src < 0)
        return err();
    int dst = parent(to, &b);
    struct stat st;
    int rc = OK;
    if (dst < 0 || fstatat(src, a, &st, AT_SYMLINK_NOFOLLOW))
        rc = err();
    else if (S_ISLNK(st.st_mode))
        rc = UNSAFE;
    else if (!fstatat(dst, b, &st, AT_SYMLINK_NOFOLLOW))
        rc = CONFLICT;
    else if (errno != ENOENT || renameat(src, a, dst, b))
        rc = err();
    close(src);
    if (dst >= 0)
        close(dst);
    return rc;
}
int disk_space(uint64_t *bytes) {
    if (!access(".full", F_OK)) {
        *bytes = 0;
        return OK;
    }
    struct statvfs st;
    if (statvfs(".", &st))
        return err();
    *bytes = (uint64_t)st.f_bavail * st.f_frsize;
    return OK;
}

static int listener(int type, int port) {
    int fd = socket(AF_INET, type, 0);
    struct sockaddr_in addr = {
        .sin_family = AF_INET, .sin_port = htons(port), .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    if (fd < 0 || bind(fd, (struct sockaddr *)&addr, sizeof addr)) {
        perror("bind");
        exit(2);
    }
    return fd;
}

int main(int argc, char **argv) {
    if (argc != 3) {
        fprintf(stderr, "usage: sim PRIVATE_DIRECTORY PORT < binary-credentials\n");
        return 2;
    }
    Credentials creds;
    if (fread(&creds, 1, sizeof creds, stdin) != sizeof creds)
        return 2;
    if (chdir(argv[1])) {
        perror("simulation directory");
        return 2;
    }
    signal(SIGPIPE, SIG_IGN);
    int tcp = listener(SOCK_STREAM, atoi(argv[2]));
    struct sockaddr_in addr;
    socklen_t len = sizeof addr;
    if (listen(tcp, 1) || getsockname(tcp, (struct sockaddr *)&addr, &len))
        return 2;
    int udp = listener(SOCK_DGRAM, ntohs(addr.sin_port));
    printf("%u\n", ntohs(addr.sin_port));
    fflush(stdout);
    for (;;) {
        struct pollfd fds[] = {{tcp, POLLIN, 0}, {udp, POLLIN, 0}};
        if (poll(fds, 2, -1) < 0)
            return 2;
        if (fds[1].revents & POLLIN) {
            uint8_t buf[23];
            len = sizeof addr;
            int n = recvfrom(udp, buf, sizeof buf, 0, (struct sockaddr *)&addr, &len);
            if (n == 22 && !memcmp(buf, M3_PROBE, 6)) {
                memcpy(buf, M3_ANSWER, 6);
                sendto(udp, buf, n, 0, (struct sockaddr *)&addr, len);
            }
        }
        if (fds[0].revents & POLLIN) {
            int fd = accept(tcp, NULL, NULL);
            if (fd < 0)
                continue;
            int yes = 1;
            setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof yes);
            m3_serve(fd, &creds);
            close(fd);
        }
    }
}
