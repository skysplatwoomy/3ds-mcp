#pragma once
#include "m3.h"
typedef uintptr_t File;
#define M3_BLOCK 8192
_Static_assert((M3_DATA - 1) % 3 == 0 && M3_BLOCK >= M3_DATA, "RGB packets must fit in scratch");
size_t m3_pack_rgb(uint8_t *out, const uint8_t *rgb, size_t bytes, size_t *consumed);
extern uint8_t m3_block[M3_BLOCK];
// Platform FS functions take canonical paths relative to the managed root.
int disk_open(File *file, const char *path, bool create, uint64_t *size);
int disk_read(File file, uint32_t off, void *buf, uint32_t n);
int disk_write(File file, uint32_t off, const void *buf, uint32_t n);
int disk_close(File file);
int disk_list(const char *path);
int disk_mkdir(const char *path);
int disk_rename(const char *from, const char *to);
int disk_delete(const char *path);
int disk_space(uint64_t *bytes);
int m3_entry(const char *name, bool dir, uint64_t size);
int m3_file_hash(const char *path, uint8_t digest[32], uint64_t *size);
int m3_stream_file(File f, uint32_t offset, uint32_t count, uint8_t *digest);
bool m3_name(const uint8_t *p, size_t n, char out[M3_PATH], bool allow_root);
int m3_restore_open(File *file, uint64_t *size);
bool dump_name(const char *name);
int dump_read(File file, uint64_t size, uint64_t id);
