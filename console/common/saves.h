// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "titles.h"

#define SAVE_PRESENT 1
#define SAVE_SECURE 2
#define SAVE_UNCERTAIN 4
#define SAVE_LIMIT (64u * 1024 * 1024)

typedef struct __attribute__((packed)) {
    uint8_t magic[4], version, flags;
    uint16_t reserved;
    uint64_t id;
    uint32_t capacity;
} SaveHeader;
_Static_assert(sizeof(SaveHeader) == 20, "save header");

int save_open(uint64_t id, SaveHeader *out);
int save_close(bool commit);
int save_each(bool write);
int save_entry(const char *name, bool directory, File file, uint64_t size);
int save_info(uint64_t id, SaveHeader *info);
int save_check(uint64_t id, const uint8_t *expected, uint32_t incoming_size, bool updating);
int save_command(uint8_t op, uint8_t *data, size_t length);
bool m3_sd_app(uint64_t id);
void m3_hex(char *out, uint64_t id);
