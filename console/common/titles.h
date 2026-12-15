#pragma once
#include "store.h"
#define M3_DEMO 0x000400000F73D100ULL
int title_list(int language);
bool title_label(uint64_t id, unsigned language, uint8_t *out);
bool m3_title_row(const Title *title, int language);
int title_info(uint64_t id, Title *out);
int title_launch(uint64_t id);
int title_close(uint64_t id);
int title_run(const char *path);
int title_install(File file, uint32_t length, Title *info, bool update, uint32_t save_bytes,
                  const char product[16], const uint8_t expected[32]);
int title_remove(uint64_t id);
int title_product(uint64_t id, char code[16]);
