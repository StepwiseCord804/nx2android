"""The dirty-page tracker's lookups through its index (nvn_dirty.c ix_find) answer as a scan of every slot does, without making one.

1) 4,000 live pools (Breath of the Wild keeps over 4,000): a write fault, a host pre-write, a protect and a span lookup each read a few slots, not all of them
2) random pools (nested, sharing edge pages, the same start twice, slots reused): find_span gives the slot a scan gives, a fault or a pre-write releases exactly the
   ranges a scan finds, with the index and without it (DM_NVN_DIRTY_INDEX=0)
3) pools come and go on two threads, one of them over the same addresses' neighbours, while a third protects and writes its own: every write is let through and seen as dirty
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_cc   # noqa: E402

HARNESS = r'''
#define _GNU_SOURCE
#include <pthread.h>
#include <sched.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
typedef struct { uint32_t numer, denom; } mach_timebase_info_data_t;
static void mach_timebase_info(mach_timebase_info_data_t *t) { t->numer = t->denom = 1; }
static uint64_t mach_absolute_time(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec; }
#define LOG(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } while (0)
#define die(...) do { LOG(__VA_ARGS__); abort(); } while (0)
static void dm_fault_hook_register(int (*fn)(void *, int, void *)) { (void)fn; }
static void dm_guest_write_prep_register(void (*fn)(void *, size_t)) { (void)fn; }
#define want(c, ...) do { if (!(c)) { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); _exit(97); } } while (0)
static __thread long g_reads;   // slots this thread looked at

DIRTY

static void segv(int s, siginfo_t *i, void *u) { (void)s; if (!on_fault(i->si_addr, 1, u)) { static const char m[] = "a write was not let through\n"; ssize_t w = write(2, m, sizeof m - 1); (void)w; _exit(98); } }
static uint8_t *g_m; static size_t g_h;   // the pools' memory, the host's page size
static uint32_t g_rnd = 12345; static uint32_t rnd(uint32_t n) { g_rnd ^= g_rnd << 13; g_rnd ^= g_rnd >> 17; g_rnd ^= g_rnd << 5; return g_rnd % n; }

static void few_slots(void) {
    enum { N = 4000 };
    for (int i = 0; i < N; i++) nvn_dirty_add_range(g_m + (size_t)i * 2 * g_h, 2 * g_h);
    uint8_t *p = g_m + (size_t)(N - 3) * 2 * g_h; long n[4];
    g_reads = 0; nvn_dirty_protect(p, g_h); n[0] = g_reads;
    g_reads = 0; *(volatile uint8_t *)p = 1; n[1] = g_reads;
    nvn_dirty_protect(p, g_h);
    g_reads = 0; prep_write(p, 2 * g_h); n[2] = g_reads;
    g_reads = 0; want(nvn_dirty_span(p, g_h), "the pool is tracked"); n[3] = g_reads;
    printf("slots read with %d pools: protect %ld, fault %ld, pre-write %ld, span %ld\n", N, n[0], n[1], n[2], n[3]);
    for (int i = 0; i < 4 && !getenv("DM_NVN_DIRTY_INDEX"); i++) want(n[i] < 32, "lookup %d read %ld slots of %d pools", i, n[i], N);
    for (int i = 0; i < N; i++) nvn_dirty_remove_range(g_m + (size_t)i * 2 * g_h);
}

static void as_a_scan(void) {
    enum { N = 300, PG = 256 }; static struct { uint8_t *p; size_t n; int on; } pool[N];
    for (int it = 0; it < 30000; it++) {
        int k = (int)rnd(N);
        if (pool[k].on) { nvn_dirty_remove_range(pool[k].p); pool[k].on = 0; int same = 0; for (int i = 0; i < N; i++) same |= pool[i].on && pool[i].p == pool[k].p; if (same) for (int i = 0; i < N; i++) if (pool[i].on && pool[i].p == pool[k].p) { nvn_dirty_remove_range(pool[i].p); pool[i].on = 0; } }
        else { size_t at = rnd(PG * 4) * (g_h / 4), n = (1 + rnd(rnd(8) ? 12 : 4 * PG)) * (g_h / 4); if (at + n > PG * g_h) n = PG * g_h - at; pool[k].p = g_m + at; pool[k].n = n; pool[k].on = 1; nvn_dirty_add_range(pool[k].p, n); }
        uintptr_t a = (uintptr_t)g_m + rnd((uint32_t)(PG * g_h)); size_t len = rnd(8) ? 1 + rnd((uint32_t)(rnd(4) ? 3 * g_h : PG * g_h)) : 0;   // (the long ones meet more ranges than the index gives: IX_MAX)
        int nr = atomic_load(&g_nr); range_t *r = NULL;
        for (int i = 0; i < nr && !r; i++) if (atomic_load(&rg(i)->live) && a >= rg(i)->base && a + len <= rg(i)->end) r = rg(i);
        want(find_span(a, len) == r, "it %d: the span's range is not the first a scan finds", it);
        // every page of every live range marked protected (the memory itself is writable: only the states are looked at), then one fault or one host write
        if (it % 16) continue;
        for (int i = 0; i < nr; i++) if (atomic_load(&rg(i)->live)) for (uintptr_t q = rg(i)->base; q < rg(i)->end; q += g_h) { atomic_store(&rg(i)->state[(q - rg(i)->base) >> g_shift], PG_PROT); atomic_store(&rg(i)->span[(q - rg(i)->base) >> g_shift], 0); }
        int fault = !(it & 16); uintptr_t lo = a & ~(g_h - 1), hi = fault || !len ? lo + g_h : (a + len + g_h - 1) & ~(g_h - 1); int any = 0;
        if (fault) want((any = on_fault((void *)a, 1, NULL)) >= 0, "-"); else { if (!len) len = 1; prep_write((void *)a, len); }
        for (int i = 0; i < nr; i++) if (atomic_load(&rg(i)->live)) for (uintptr_t q = rg(i)->base; q < rg(i)->end; q += g_h) {
            int in = q >= lo && q < hi; if (in && fault) any |= 2;
            want(atomic_load(&rg(i)->state[(q - rg(i)->base) >> g_shift]) == (in ? PG_NONE : PG_PROT), "it %d: slot %d page %p of a %s at %p is %s", it, i, (void *)q, fault ? "fault" : "host write", (void *)a, in ? "still protected" : "released"); }
        want(!fault || any == 0 || any == 3, "it %d: the fault's answer", it);
    }
    for (int k = 0; k < N; k++) if (pool[k].on) nvn_dirty_remove_range(pool[k].p);
}

static atomic_int g_stop;
static void *churn(void *arg) {   // pools made and dropped, 64 at a time, each over a page beside the writer's
    uint8_t *m = g_m + (size_t)(uintptr_t)arg * g_h;
    while (!atomic_load(&g_stop)) { for (int i = 0; i < 64; i++) nvn_dirty_add_range(m + (size_t)i * 4 * g_h, g_h); for (int i = 0; i < 64; i++) nvn_dirty_remove_range(m + (size_t)i * 4 * g_h); }
    return NULL;
}
static void under_change(void) {
    for (int i = 0; i < 64; i++) nvn_dirty_add_range(g_m + (size_t)i * 4 * g_h, 2 * g_h);
    pthread_t t[2]; for (int i = 0; i < 2; i++) want(!pthread_create(&t[i], NULL, churn, (void *)(uintptr_t)(2 + i)), "thread");
    uint64_t t0 = mach_absolute_time(); long n = 0;
    while (mach_absolute_time() - t0 < 1500000000ull) for (int i = 0; i < 64; i++, n++) {
        uint8_t *p = g_m + (size_t)i * 4 * g_h; uint64_t st = nvn_dirty_now();
        nvn_dirty_protect(p, 2 * g_h); want(!nvn_dirty_since(p, 2 * g_h, atomic_load(&find_span((uintptr_t)p, 1)->last)), "clean");
        st = nvn_dirty_now(); *(volatile uint8_t *)p = 1; want(nvn_dirty_since(p, 2 * g_h, st), "round %ld: a write was not seen", n);
    }
    atomic_store(&g_stop, 1); for (int i = 0; i < 2; i++) pthread_join(t[i], NULL);
    for (int i = 0; i < 64; i++) nvn_dirty_remove_range(g_m + (size_t)i * 4 * g_h);
    int live, slots; uint64_t adds; nvn_dirty_slot_stats(&live, &slots, &adds); want(!live, "%d ranges left", live); want(n > 0, "no rounds");
}

int main(void) {
    struct sigaction sa; memset(&sa, 0, sizeof sa); sa.sa_sigaction = segv; sa.sa_flags = SA_SIGINFO; sigaction(SIGSEGV, &sa, NULL); sigaction(SIGBUS, &sa, NULL);
    g_h = (size_t)getpagesize(); g_m = mmap(NULL, 8000 * g_h, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0); if (g_m == MAP_FAILED) return 2;
    few_slots(); as_a_scan(); under_change(); puts("all passed"); return 0;
}
'''


class DirtyIndex(unittest.TestCase):
    @unittest.skipUnless(host_cc.posix(), 'a POSIX host C compiler is required (<sys/mman.h>, pthread, signals)')
    def test_lookups_answer_as_a_scan_of_every_slot(self):
        src = (Path(__file__).resolve().parents[1] / 'nxnative/dm/gfx/nvn/nvn_dirty.c').read_text(encoding='utf-8')
        src = '\n'.join(s for s in src.splitlines() if not s.startswith('#include'))
        self.assertEqual(src.count('static inline range_t *rg(int i) { return'), 1)
        src = src.replace('static inline range_t *rg(int i) { return', 'static inline range_t *rg(int i) { g_reads++; return')
        with tempfile.TemporaryDirectory(prefix='nx2a-dirty-index-') as tmp:
            c, exe = Path(tmp) / 't.c', Path(tmp) / 't'
            c.write_text(HARNESS.replace('DIRTY\n', src + '\n', 1), encoding='utf-8')
            subprocess.run(['cc', '-std=gnu11', '-pthread', '-O2', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-Wno-unused-parameter',
                            '-Wno-misleading-indentation', str(c), '-o', str(exe)], check=True, timeout=120)
            for index in (None, '0'):
                env = {k: v for k, v in os.environ.items() if k != 'DM_NVN_DIRTY_INDEX'}
                if index is not None:
                    env['DM_NVN_DIRTY_INDEX'] = index
                r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=120, env=env)
                self.assertEqual(r.returncode, 0, f'DM_NVN_DIRTY_INDEX={index}: {r.stdout}{r.stderr}')


if __name__ == '__main__':
    unittest.main()
