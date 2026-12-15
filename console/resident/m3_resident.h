#pragma once
#include <3ds.h>
#include "m3.h"

void m3_start(void);
void m3_stop(void);
void m3_suspend(bool sleeping);
void m3_overlay(bool visible);
void m3_redirect(const u32 words[4]);
void m3_menu(void);
int m3_result(Result r);
int m3_application(uint64_t *id, uint32_t *pid, uint8_t *media);
bool m3_sd_open(Credentials *keys);
void m3_sd_close(void);
