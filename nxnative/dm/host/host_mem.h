// DM_HOST_MEMCPY=1 (start-up; 0 by default): the SDK's memcpy, memmove and memset bound to the phone's own. They are bound at load (loader.c bind_sym), so env.txt switches them without a
// new port, and a call costs what it did: the module's import slot holds the C library's function itself, no stub between. The SDK's are written for the Switch's Cortex-A57; bionic picks a
// variant for the phone's CPU at start-up (128-bit loads and stores on Cortex cores, non-temporal pairs above 48 KB on Oryon, FEAT_MOPS instructions where the kernel offers them).
// Which is faster on a phone was never measured, so it is off, and when on the log says what both take there.
// Why it is safe on a guest thread: the C library's versions are leaf assembly functions that use no stack and no thread-local storage, take no lock, and leave x18 alone. A write that
// faults on a page the dirty-page tracker protected is handled by address (crash.c on_crash, nvn_dirty.c on_fault), whoever's code wrote. memcpy is bound to memmove, so a game whose
// regions overlap gets the bytes a correct copy gives. What does change: a thread the garbage collector stops is not stopped inside the C library (hle_thread.c on_pause_sig), so a stop
// that lands in a long copy waits for its end. Not taken: memcmp and strcmp (only the sign of the result is defined, and a game may use the value), the math functions (the last bit of a
// result may differ), malloc (its blocks must lie in the guest's address space). A game's own memcpy inside main never came through here and stays.
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>

static struct { const char *name; void *host, *sdk; unsigned n; } g_hm[] = {{"memcpy", (void *)memmove}, {"memmove", (void *)memmove}, {"memset", (void *)memset}};
enum { HM_N = sizeof g_hm / sizeof *g_hm };
static int host_mem_index(const char *name) {   // -1: the switch is off or it is another symbol
    static int on = -1; if (on < 0) { const char *e = getenv("DM_HOST_MEMCPY"); on = e && atoi(e) > 0; }
    if (on) for (int i = 0; i < HM_N; i++) if (!strcmp(g_hm[i].name, name)) return i;
    return -1;
}
static void *host_mem_bind(int i, void *sdk) { g_hm[i].sdk = sdk; g_hm[i].n++; return g_hm[i].host; }

// ns a call of f (a memcpy, or a memset when set): the best of 5 rounds
static double host_mem_ns(void *f, int set, uint8_t *d, uint8_t *s, size_t n) {
    unsigned k = n < 65536 ? (unsigned)(65536 / n) : 1; uint64_t best = UINT64_MAX;
    for (int r = 0; r < 5; r++) {
        uint64_t t = now_ns();
        for (unsigned i = 0; i < k; i++) if (set) ((void *(*)(void *, int, size_t))f)(d, 0, n); else ((void *(*)(void *, const void *, size_t))f)(d, s, n);
        t = now_ns() - t; if (t < best) best = t;
    }
    return (double)best / k;
}
// After loading (the SDK's code is executable then), a few ms: how many references were bound, and the SDK's time against the phone's on this core
static void host_mem_log(void) {
    static const size_t len[] = {16, 256, 4096, 65536, 1 << 20};
    unsigned n = 0; for (int i = 0; i < HM_N; i++) n += g_hm[i].n;
    uint8_t *b = n ? malloc((2 << 20) + 256) : NULL; if (!b) return;
    memset(b, 1, (2 << 20) + 256); char l[512]; int p = 0; l[0] = 0;
    for (int i = 0; i < HM_N; i += 2) if (g_hm[i].sdk)   // memcpy and memset
        for (int k = 0; k < 5; k++) p += snprintf(l + p, sizeof l - (size_t)p, "%s%s %zu B %.1f / %.1f", p ? ", " : "", g_hm[i].name, len[k],
                                                  host_mem_ns(g_hm[i].sdk, i == 2, b, b + (1 << 20) + 136, len[k]), host_mem_ns(g_hm[i].host, i == 2, b, b + (1 << 20) + 136, len[k]));
    free(b);
    LOG("memcpy, memmove, memset: the phone's instead of the SDK's in %u references (DM_HOST_MEMCPY=1); ns a call, SDK / phone: %s", n, l);
}
