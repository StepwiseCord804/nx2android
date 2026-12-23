"""host/host_mem.h (DM_HOST_MEMCPY): which imports go to the phone's C library, through loader.c's own bind_sym.

1) off by default: every import is bound to the module that defines it
2) on: memcpy, memmove and memset defined by the sdk module go to the C library, also the sdk's own references; memcmp and other names do not, nor a memcpy the game's main defines
3) memcpy is bound to a function that copies overlapping regions right in both directions, at every size class
4) the log line says how many references were bound and the time of both versions
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_cc   # noqa: E402

HOST = Path(__file__).resolve().parent.parent / 'nxnative/dm/host'
HARNESS = r'''
#define _GNU_SOURCE
#include <elf.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#define LOG(...) do { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } while (0)
static uint64_t now_ns(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint64_t)t.tv_sec * 1000000000u + (uint64_t)t.tv_nsec; }
typedef struct { char name[16]; uint8_t *base; size_t size; const Elf64_Sym *symtab; const char *strtab; } module_t;
static module_t g_mod[2]; static uint8_t img[2][256];
static int g_main_has;   // main brings its own memcpy
static module_t *module_of(const void *p) { for (int i = 0; i < 2; i++) if ((const uint8_t *)p >= g_mod[i].base && (const uint8_t *)p < g_mod[i].base + g_mod[i].size) return &g_mod[i]; return NULL; }
static const char *const names[] = {"", "memcpy", "memmove", "memset", "memcmp", "strlen", "nothing"};
static void *loaded_sym(const char *n) {
    if (g_main_has && !strcmp(n, "memcpy")) return img[0] + 8;
    for (int i = 1; i < 6; i++) if (!strcmp(n, names[i])) return img[1] + 16 * i;
    return NULL; }
static void *force_lookup(const char *n) { (void)n; return NULL; }
static int hle_implements(const char *n) { (void)n; return 0; }
static uint64_t resolve_sym(module_t *m, const char *n) { (void)m; void *p = loaded_sym(n); return p ? (uint64_t)p : 7; }
#include "host_mem.h"
@BIND@
#define want(c, ...) do { if (!(c)) { fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); return 97; } } while (0)
static char strs[128]; static Elf64_Sym syms[7];
static void *bind(int mod, int i) { int other, weak0; Elf64_Sym s = syms[i]; if (mod && i < 6) { s.st_shndx = 1; s.st_value = 16 * i; } return (void *)bind_sym(&g_mod[mod], &s, &other, &weak0); }
int main(int argc, char **argv) {
    int on = argc > 1 && atoi(argv[1]), at = 1; if (argc > 1) setenv("DM_HOST_MEMCPY", argv[1], 1);
    for (int i = 1; i < 7; i++) { syms[i] = (Elf64_Sym){.st_name = (uint32_t)at, .st_info = STB_GLOBAL << 4}; strcpy(strs + at, names[i]); at += (int)strlen(names[i]) + 1; }
    for (int i = 0; i < 2; i++) { strcpy(g_mod[i].name, i ? "sdk" : "main"); g_mod[i].base = img[i]; g_mod[i].size = 256; g_mod[i].strtab = strs; g_mod[i].symtab = syms; }
    for (int mod = 0; mod < 2; mod++) for (int i = 1; i < 6; i++) {
        void *p = bind(mod, i), *sdk = img[1] + 16 * i;
        want(on && i < 4 ? p == (i == 3 ? (void *)memset : (void *)memmove) : p == sdk, "%s of %s went to %p (sdk %p)", names[i], g_mod[mod].name, p, sdk); }
    want(bind(0, 6) == (void *)7, "an unknown import");
    g_main_has = 1; want(bind(0, 1) == img[0] + 8 && bind(1, 1) == img[0] + 8, "the game's own memcpy was replaced"); g_main_has = 0;
    if (on) {
        void *(*cp)(void *, const void *, size_t) = (void *(*)(void *, const void *, size_t))bind(0, 1); static uint8_t a[70000], b[70000];
        static const size_t n[] = {0, 1, 7, 16, 33, 100, 129, 300, 4096, 60000};
        for (int k = 0; k < 10; k++) for (int d = -70; d <= 70; d++) {
            for (size_t i = 0; i < sizeof a; i++) a[i] = b[i] = (uint8_t)(i * 31 + (i >> 8));
            want(cp(a + 100 + d, a + 100, n[k]) == a + 100 + d, "the return value");
            for (size_t i = 0; i < sizeof a; i++) want(a[i] == (i >= (size_t)(100 + d) && i < (size_t)(100 + d) + n[k] ? b[i - (size_t)d] : b[i]), "overlap by %d, %zu bytes: byte %zu", d, n[k], i); }
        for (int i = 0; i < HM_N; i++) want(g_hm[i].n == 2 + (i == 0) && g_hm[i].sdk == img[1] + 16 * (i + 1), "%s counted %u", g_hm[i].name, g_hm[i].n);
        for (int i = 0; i < HM_N; i++) g_hm[i].sdk = g_hm[i].host;   // something that can run here in the SDK's place
    }
    host_mem_log(); return 0;
}
'''


@unittest.skipUnless(sys.platform == 'linux' and host_cc.posix(), 'needs a Linux C compiler')
class HostMem(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = (HOST / 'loader.c').read_text(encoding='utf-8'); i = src.index('static uint64_t bind_sym('); bind = src[i:src.index('\n}\n', i) + 3]
        cls.dir = tempfile.TemporaryDirectory(); cls.exe = Path(cls.dir.name) / 't'; c = Path(cls.dir.name) / 't.c'; c.write_text(HARNESS.replace('@BIND@', bind), encoding='utf-8')
        subprocess.run(['cc', '-O1', '-Wall', '-Werror', '-Wno-unused-function', '-I', str(HOST), str(c), '-o', str(cls.exe)], check=True)

    @classmethod
    def tearDownClass(cls): cls.dir.cleanup()

    def run_with(self, *a):
        r = subprocess.run([str(self.exe), *a], capture_output=True, text=True, timeout=60, env={k: v for k, v in os.environ.items() if k != 'DM_HOST_MEMCPY'})
        self.assertEqual(r.returncode, 0, r.stderr); return r.stderr

    def test_off_by_default(self):
        self.assertEqual(self.run_with(), ''); self.assertEqual(self.run_with('0'), '')

    def test_on(self):
        out = self.run_with('1')
        self.assertRegex(out, r"the phone's instead of the SDK's in 7 references \(DM_HOST_MEMCPY=1\); ns a call, SDK / phone: memcpy 16 B [\d.]+ / [\d.]+, .*memset 1048576 B [\d.]+ / [\d.]+\n$")


if __name__ == '__main__':
    unittest.main()
