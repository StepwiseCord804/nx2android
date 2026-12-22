// Transparent huge pages for the game's memory (Android and Linux; DM_THP). Android's kernels are built with huge pages for memory that asks for them (GKI's gki_defconfig since
// android12-5.4: CONFIG_TRANSPARENT_HUGEPAGE_MADVISE), and nothing asked: the game's code ran on 4 KB pages, tens of MB of it against an L2 TLB that holds 1,000 to 3,000 pages.
// Bionic's linker asks the same way for a library's 2 MB aligned code; the game's modules are anonymous memory the loader fills, which needs no alignment in a file.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#if (defined(__ANDROID__) || defined(__linux__)) && defined(MADV_HUGEPAGE)
#define THP_BLOCK ((uintptr_t)2 << 20)
enum { THP_SLOW_US = 2000, THP_SLOW_TOTAL_US = 250000 };
// DM_THP: 0 = none, 1 (default) = the modules, 2 = also the heap and the alias region. A 16 KB page kernel's huge page is 32 MB, too large to find or to fill: none there
static int thp_mode(void) { const char *e = getenv("DM_THP"); return getpagesize() != 4096 ? 0 : e && *e ? atoi(e) : 1; }
static inline uint64_t thp_us(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint64_t)t.tv_sec * 1000000 + (uint64_t)t.tv_nsec / 1000; }
// memcpy into memory nothing has touched yet, on huge pages where whole 2 MB blocks of it lie inside [to, to+n): every byte of them is written here, so they take no memory
// that 4 KB pages would not. The kernel may compact memory to find each block (in this thread, at the first touch): blocks slower than THP_SLOW_US add up in *slow, and past
// THP_SLOW_TOTAL_US the rest takes 4 KB pages, so a device with fragmented memory starts at most about that much later
static inline void thp_copy(uint8_t *to, const uint8_t *from, size_t n, uint64_t *slow) {
    uintptr_t t = (uintptr_t)to, a = (t + THP_BLOCK - 1) & ~(THP_BLOCK - 1), e = (t + n) & ~(THP_BLOCK - 1);
    if (thp_mode() < 1 || e <= a || *slow > THP_SLOW_TOTAL_US || madvise((void *)a, e - a, MADV_HUGEPAGE)) { memcpy(to, from, n); return; }
    size_t o = a - t; memcpy(to, from, o);
    while (t + o < e) {
        uint64_t t0 = thp_us(); memcpy(to + o, from + o, THP_BLOCK); o += THP_BLOCK;
        uint64_t us = thp_us() - t0; if (us > THP_SLOW_US) *slow += us - THP_SLOW_US;
        if (*slow > THP_SLOW_TOTAL_US && t + o < e) { madvise((void *)(t + o), e - (t + o), MADV_NOHUGEPAGE); break; }
    }
    memcpy(to + o, from + o, n - o);
}
// DM_THP=2: a region of the guest's address space (reserved, nothing touched) asks for huge pages; what the game then maps in it (SetHeapSize, MapPhysicalMemory: mprotect) gets one at the
// first touch of any 2 MB block mapped whole. Opt-in: memory the game maps and uses sparsely grows, up to 2 MB a touched block, toward what it mapped; and a memory pool's hardware
// buffer put over part of a huge page leaves the rest of it allocated until the kernel is short of memory
static inline int thp_ask(void *at, size_t n) { return thp_mode() >= 2 && !madvise(at, n, MADV_HUGEPAGE); }
// The process's anonymous memory and the part of it on huge pages, in KB (/proc/self/smaps_rollup, Linux 4.14 and later: it walks every page table, so not every frame). 0 = read
static inline int thp_read(long *anon, long *huge) {
    FILE *f = fopen("/proc/self/smaps_rollup", "r"); if (!f) return -1;
    char l[256]; *anon = *huge = 0; while (fgets(l, sizeof l, f)) { sscanf(l, "Anonymous: %ld", anon); sscanf(l, "AnonHugePages: %ld", huge); }
    fclose(f); return 0;
}
#endif
