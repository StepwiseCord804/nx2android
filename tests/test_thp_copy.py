"""host/thp.h thp_copy: the loader's copy of a module image onto transparent huge pages (DM_THP).

1) the bytes are memcpy's at any offset and size, none written outside
2) only whole 2 MB blocks inside the copied bytes ask for huge pages (a sparse bss behind them must not grow), none with DM_THP=0 or on a 16 KB page kernel
3) a device that is slow to find huge pages gives the rest 4 KB pages after THP_SLOW_TOTAL_US, and later copies ask for none
4) DM_THP=2 only: a reserved region asks; a part mapped and unmapped as SVC 0x2C / 0x2D do reads zero again and its neighbours keep their bytes
5) where the host's kernel gives huge pages, a block stays one after its segment is sealed read-only + execute
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_cc   # noqa: E402

HOST = Path(__file__).resolve().parent.parent / 'nxnative/dm/host'
HARNESS = r'''
#define _GNU_SOURCE
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
static uintptr_t g_ha, g_he, g_na, g_ne; static int g_huge, g_no, g_page = 4096; static long g_step, g_us;
static int t_madvise(void *a, size_t n, int how) {
    if (how == MADV_HUGEPAGE) { g_huge++; g_ha = (uintptr_t)a; g_he = g_ha + n; }
    if (how == MADV_NOHUGEPAGE) { g_no++; g_na = (uintptr_t)a; g_ne = g_na + n; }
    return madvise(a, n, how); }
static int t_clock(clockid_t c, struct timespec *t) { (void)c; g_us += g_step; t->tv_sec = g_us / 1000000; t->tv_nsec = g_us % 1000000 * 1000; return 0; }
static int t_page(void) { return g_page; }
#define madvise t_madvise
#define clock_gettime t_clock
#define getpagesize t_page
#include "thp.h"
#undef madvise
#define want(c, ...) do { if (!(c)) { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); return 97; } } while (0)
#define M ((size_t)1 << 20)
int main(void) {
    size_t cap = 24 * M; uint8_t *src = malloc(cap); for (size_t i = 0; i < cap; i++) src[i] = (uint8_t)(i * 31 + (i >> 11) + 1);
    static const size_t at[] = {0, 4096, 2 * M, 2 * M - 4096, 3 * M + 0x4000}, len[] = {1, 4096, M, 2 * M, 2 * M + 4096, 7 * M + 123, 16 * M};
    for (unsigned i = 0; i < 5; i++) for (unsigned j = 0; j < 7; j++) {
        uint8_t *b = mmap(NULL, cap, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0), *t = b + at[i]; size_t n = len[j]; uint64_t slow = 0;
        g_huge = g_no = 0; g_ha = g_he = 0; thp_copy(t, src, n, &slow);
        want(!memcmp(t, src, n), "the bytes differ at +%zu, %zu bytes", at[i], n);
        for (size_t k = 0; k < cap; k++) want((k >= at[i] && k < at[i] + n) || !b[k], "a byte outside was written");
        uintptr_t a = ((uintptr_t)t + 2 * M - 1) & ~(2 * M - 1), e = ((uintptr_t)t + n) & ~(2 * M - 1);
        want(e > a ? g_huge == 1 && g_ha == a && g_he == e : !g_huge, "the huge page range is not the whole blocks inside the copy");
        want(!g_no && !slow, "a fast copy gave up"); munmap(b, cap);
    }
    uint8_t *b = mmap(NULL, cap, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0); uint64_t slow = 0; long an, hp;
    setenv("DM_THP", "0", 1); g_huge = 0; thp_copy(b, src, cap, &slow); want(!g_huge && !memcmp(b, src, cap), "DM_THP=0 asked for huge pages"); unsetenv("DM_THP");
    g_page = 16384; thp_copy(b, src, cap, &slow); want(!g_huge, "a 16 KB page kernel was asked for huge pages"); g_page = 4096;
    munmap(b, cap); b = mmap(NULL, cap, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0);
    g_step = 100000; thp_copy(b, src, cap, &slow); g_step = 0;   // 100 ms a block: the third passes the total
    want(!memcmp(b, src, cap) && g_huge == 1 && g_no == 1 && g_ne == g_he && g_na == g_ha + 6 * M, "a slow device did not get 4 KB pages for the rest");
    thp_copy(b, src, cap, &slow); want(g_huge == 1, "a later copy asked again");
    uint8_t *r = mmap(NULL, cap, PROT_NONE, MAP_PRIVATE | MAP_ANON | MAP_NORESERVE, -1, 0);
    g_huge = 0; want(!thp_ask(r, cap) && !g_huge, "the heap asked for huge pages by default");
    setenv("DM_THP", "2", 1); want(thp_ask(r, cap) && g_huge == 1 && g_ha == (uintptr_t)r && g_he == g_ha + cap, "DM_THP=2 did not ask for the region"); unsetenv("DM_THP");
    want(!mprotect(r, 8 * M, PROT_READ | PROT_WRITE), "map"); memset(r, 7, 8 * M);
    want(!madvise(r + 3 * M, M / 2, MADV_DONTNEED) && !mprotect(r + 3 * M, M / 2, PROT_NONE) && !mprotect(r + 3 * M, M / 2, PROT_READ | PROT_WRITE), "unmap, map");
    for (size_t k = 0; k < 8 * M; k++) want(r[k] == (k >= 3 * M && k < 3 * M + M / 2 ? 0 : 7), "byte %zu after a partial unmap", k);
    munmap(r, cap);
    munmap(b, cap); b = mmap(NULL, cap, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANON, -1, 0); slow = 0;
    thp_copy(b, src, cap, &slow); want(!mprotect(b, 12 * M, PROT_READ | PROT_EXEC), "seal");
    if (thp_read(&an, &hp)) hp = -1;
    printf("%ld\n", hp); return 0;
}
'''


@unittest.skipUnless(sys.platform == 'linux' and host_cc.posix(), 'needs a Linux C compiler')
class ThpCopy(unittest.TestCase):
    def test_copy(self):
        with tempfile.TemporaryDirectory() as d:
            c, exe = Path(d) / 't.c', Path(d) / 't'
            c.write_text(HARNESS, encoding='utf-8')
            r = subprocess.run(['cc', '-std=gnu11', '-O1', '-Wall', '-Werror', f'-I{HOST}', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60, env={k: v for k, v in os.environ.items() if k != 'DM_THP'})
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            try: on = '[never]' not in Path('/sys/kernel/mm/transparent_hugepage/enabled').read_text() and os.sysconf('SC_PAGE_SIZE') == 4096
            except OSError: on = False
            if on: print(f'AnonHugePages after sealing: {int(r.stdout) >> 10} MB of 24')   # (not asserted: a host with fragmented memory has none to give)

    def test_the_loader_copies_every_image_with_it(self):
        s = (HOST / 'loader.c').read_text(encoding='utf-8')
        body = s[s.rindex('static void map_image(module_t *m, const char *dir) {'):s.index('void load_modules(')]
        self.assertEqual(body.count('image_copy('), 3)
        self.assertNotIn('memcpy(', body)


if __name__ == '__main__':
    unittest.main()
