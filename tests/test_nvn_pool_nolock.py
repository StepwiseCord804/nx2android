"""DM_NVN_POOL_NOLOCK=1: a memory pool is made while the replay thread holds the replay lock (hle_nvn.c pool_make); without it, or at 0, the maker waits as before.
A pool that goes still drains the replay and takes the lock."""
from pathlib import Path
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc   # noqa: E402
import host_cc   # noqa: E402

HARNESS = r'''
#define _GNU_SOURCE
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#include <unistd.h>
typedef struct { uint8_t *mem; uint64_t size; int flags; } pool_t;
#define LOG(...) do { printf(__VA_ARGS__); putchar('\n'); } while (0)
static uint64_t now_ns(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec; }
static pthread_mutex_t g_sub_mu = PTHREAD_MUTEX_INITIALIZER; static atomic_int g_added, g_flagged; static int g_async;
static int nvn_async(void) { return g_async; }
static void replay_lock(void) { if (nvn_async()) pthread_mutex_lock(&g_sub_mu); }
static void replay_unlock(void) { if (nvn_async()) pthread_mutex_unlock(&g_sub_mu); }
static void mtl_pool_add(const void *mem, uint64_t size) { if (mem && size == 4096) atomic_fetch_add(&g_added, 1); }
static void vk_pool_set_flags(const void *mem, int flags) { if (mem && flags == 5 && atomic_load(&g_added) > atomic_load(&g_flagged)) atomic_fetch_add(&g_flagged, 1); }
CUT
static uint8_t g_mem[4096];
static void *maker(void *a) { (void)a; pool_t p = {g_mem, 4096, 5}; pool_make(&p); return NULL; }
int main(int argc, char **argv) {
    g_async = argc > 1 && atoi(argv[1]); pthread_t t; pthread_mutex_lock(&g_sub_mu);   // the replay thread in a submission
    if (pthread_create(&t, NULL, maker, NULL)) return 2;
    int during = 0; for (int i = 0; i < 100 && !during; i++) { usleep(3000); during = atomic_load(&g_flagged); }
    pthread_mutex_unlock(&g_sub_mu); pthread_join(t, NULL);
    printf("during=%d after=%d\\n", during, atomic_load(&g_flagged)); return 0;
}
'''


class PoolNoLock(unittest.TestCase):
    @unittest.skipUnless(host_cc.posix(), 'a POSIX host C compiler is required (pthread, setenv)')
    def test_a_pool_is_made_beside_the_replay(self):
        src = csrc.read('nxnative/dm/gfx/nvn/hle_nvn.c')
        cut = csrc.function(src, 'static void pool_make(const pool_t *o) {', 'hle_nvn.c')
        self.assertIn('nvn_dirty_add_range(o->mem, o->size); pool_make(o);', csrc.function(src, 'NVN(nvnMemoryPoolInitialize,'))
        gone = csrc.between(src, 'NVN(nvnMemoryPoolFinalize,', 'static void ft_flush')
        self.assertLess(gone.index('nvn_drain();'), gone.index('replay_lock(); mtl_pool_del('))
        with tempfile.TemporaryDirectory(prefix='nx2a-pool-nolock-') as tmp:
            c, exe = Path(tmp) / 't.c', Path(tmp) / 't'
            c.write_text(HARNESS.replace('CUT\n', cut, 1), encoding='utf-8')
            subprocess.run(['cc', '-std=gnu11', '-pthread', '-O1', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], check=True, timeout=60)
            for asynchronous, nolock, during in ((1, None, 0), (1, '0', 0), (1, '1', 1), (0, None, 1)):
                env = {k: v for k, v in os.environ.items() if k != 'DM_NVN_POOL_NOLOCK'}
                if nolock is not None:
                    env['DM_NVN_POOL_NOLOCK'] = nolock
                r = subprocess.run([str(exe), str(asynchronous)], capture_output=True, text=True, timeout=60, env=env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(f'during={during} after=1', r.stdout, (asynchronous, nolock))
                self.assertEqual('waited' in r.stdout, not during, r.stdout)


if __name__ == '__main__':
    unittest.main()
