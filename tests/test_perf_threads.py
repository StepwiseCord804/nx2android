"""The ADPF session's thread scan (nxnative/dm/android/perf_android.c hint_threads_scan): the threads that used the CPU since the last look join the session, idle
ones do not, and the scan, which runs on the presenting thread, opens no file per thread. Cut from the source and run on real threads."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402

HEAD = r'''
#define _GNU_SOURCE
#include <dirent.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>
#define LOG(...) ((void)0)
static int nopen; static FILE *count_open(const char *p, const char *m) { nopen++; return (fopen)(p, m); }
#define fopen count_open
typedef struct APerformanceHintManager APerformanceHintManager; typedef struct APerformanceHintSession APerformanceHintSession;
static int32_t set[10]; static int nset;
static int set_threads(APerformanceHintSession *s, const int32_t *t, size_t n) { (void)s; memcpy(set, t, n * sizeof *t); nset = (int)n; return 0; }
static struct { int (*set_threads)(APerformanceHintSession *, const int32_t *, size_t); void (*close)(APerformanceHintSession *);
                APerformanceHintSession *(*create)(APerformanceHintManager *, const int32_t *, size_t, int64_t); } H = {set_threads, 0, 0};
static APerformanceHintManager *g_hint_mgr; static APerformanceHintSession *g_hint = (void *)8; static int64_t g_hint_target; static int32_t g_hint_tids[10]; static int g_hint_n;
static int64_t perf_now(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return (int64_t)ts.tv_sec * 1000000000 + ts.tv_nsec; }
'''
MAIN = r'''
static _Atomic int stop, tid[4];
static int64_t cpu(void) { struct timespec ts; clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts); return (int64_t)ts.tv_sec * 1000000000 + ts.tv_nsec; }
static void *work(void *a) {   // 0: busy, 1: 5 ms of every 15 or so, 2: about 1%, 3: nothing
    int k = (int)(intptr_t)a; tid[k] = (int)syscall(SYS_gettid); static const int run[4] = {2000, 5000, 200, 0}, idle[4] = {0, 10000, 20000, 20000};
    while (!stop) { for (int64_t e = cpu() + run[k] * 1000ll; cpu() < e;) ; if (idle[k]) usleep((useconds_t)idle[k]); }
    return NULL;
}
static int in(int t) { for (int i = 0; i < nset; i++) if (set[i] == t) return 1; return 0; }
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "line %d: %s (%d threads set)\n", __LINE__, #c, nset); return 1; } } while (0)
int main(void) {
    int self = (int)syscall(SYS_gettid); pthread_t t[4];
    for (intptr_t i = 0; i < 4; i++) pthread_create(&t[i], NULL, work, (void *)i);
    usleep(300000); hint_threads_scan(self); CHECK(nset == 1 && in(self));   // the first look only takes the times
    usleep(1000000); hint_threads_scan(self);
    CHECK(in(self) && in(tid[0]) && in(tid[1])); CHECK(!in(tid[2]) && !in(tid[3])); CHECK(set[1] == tid[0]);   // the busiest first
    CHECK(!nopen); stop = 1; for (int i = 0; i < 4; i++) pthread_join(t[i], NULL);
    usleep(200000); hint_threads_scan(self); CHECK(nset == 1 && in(self));   // they ended
    return 0;
}
'''


@unittest.skipUnless(sys.platform.startswith('linux') and (shutil.which('cc') or shutil.which('clang')), 'Linux and a C compiler (/proc, the per-thread CPU clocks)')
class PerfThreads(unittest.TestCase):
    def test_busy_threads_join_the_session(self):
        src = csrc.read('nxnative/dm/android/perf_android.c')
        body = HEAD + csrc.function(src, 'static uint64_t task_cpu_ns(int tid) {', 'perf_android.c') + csrc.function(src, 'static void hint_threads_scan(int32_t self) {', 'perf_android.c') + MAIN
        with tempfile.TemporaryDirectory() as tmp:
            c, exe = Path(tmp) / 'scan.c', Path(tmp) / 'scan'
            c.write_text(body, encoding='utf-8')
            r = subprocess.run([shutil.which('cc') or shutil.which('clang'), '-std=gnu11', '-O1', '-o', str(exe), str(c), '-lpthread'], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(exe)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
