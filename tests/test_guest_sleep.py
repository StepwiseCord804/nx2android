"""hle_thread.c's timed waits on a simulated clock: a guest sleep (sleep_precise) ends on time with few wake-ups, and a run of yields (yield_backoff_ns) backs off."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402

HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#define LOG(...) ((void)0)
static uint64_t t_now, late_ns; static int calls;
static uint64_t now_ns(void) { return t_now; }
static int fake_sleep(const struct timespec *ts, void *r) { (void)r; t_now += (uint64_t)ts->tv_sec * 1000000000u + (uint64_t)ts->tv_nsec + late_ns; calls++; return 0; }   // every sleep wakes late_ns late
#define nanosleep fake_sleep
'''
MAIN = r'''
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "line %d: %s (sleep %.2f ms, wake %llu us late, %d calls, ended %lld ns off)\n", __LINE__, #c, ns / 1e6, (unsigned long long)late_ns / 1000, calls, (long long)(t_now - dl)); return 1; } } while (0)
int main(int argc, char **argv) {
    int old = argc > 1, sum = 0, sum_old = 0; (void)argv;
    static const uint64_t late[] = {0, 30, 55, 80, 110, 150, 400}, len[] = {25, 90, 250, 399, 1000, 2000, 5000, 16000, 33000, 200000, 5000000};
    for (int l = 0; l < 7; l++) for (int k = 0; k < 11; k++) {
        uint64_t ns = len[k] * 1000, dl; late_ns = late[l] * 1000; t_now = 7000000000ull; dl = t_now + ns; calls = 0;
        uint64_t sim = t_now; int want = 0;   // the steps of 3/4 of the remaining time
        for (int i = 0; i < 16 && sim + 20000 < dl; i++) { uint64_t rem = dl - sim; sim += (rem < 100000 ? rem : rem - rem / 4) + late_ns; want++; }
        sleep_precise(dl);
        CHECK((int64_t)(t_now - dl) >= -20000 && (int64_t)(t_now - dl) <= (int64_t)late_ns);   // at most 20 us early, never later than one wake is
        if (old || ns < 400000) CHECK(calls == want && t_now == sim); else CHECK(calls <= want);
        if (!old && late[l] == 110 && len[k] >= 1000 && len[k] <= 33000) CHECK((int64_t)(t_now - dl) <= 60000);   // most of a late wake lands in what the step before it left
        if (late[l] >= 55 && late[l] <= 150 && len[k] >= 1000 && len[k] <= 33000) { sum += calls; sum_old += want; }   // what a wake costs: the 50 us timer slack and the core's own time
    }
    if (!old && sum * 100 > sum_old * 75) { fprintf(stderr, "%d sleeps where the old steps took %d\n", sum, sum_old); return 1; }
    return 0;
}
'''
YIELD = r'''
#define sched_yield() ((void)(t_now += 1000))
typedef struct { uint64_t nyield, nbackoff, nsvc, yrun_svc, yrun_t0, yrun_sig, yret, yidle_t0; uint32_t handle; int sleeping; } thr_t;
static uint64_t g_main_yield_ns, g_main_yield_n;
static int bg_nap(int64_t ns) { (void)ns; return 0; }
static void yield_watch(thr_t *me, uint64_t now, uint64_t fp, uint64_t site) { (void)me; (void)now; (void)fp; (void)site; }
'''
YIELD_MAIN = r'''
static thr_t T; static uint64_t R[31];
// the thread polls for ns, then does `job` ns of work with no SVC and its registers unchanged, n times: the sleeps, and the longest one
static void poll(uint64_t ns, uint64_t job, int n, uint64_t *longest) {
    *longest = 0; calls = 0;
    while (n--) { for (uint64_t end = t_now + ns; t_now < end;) { T.nsvc++; uint64_t t = t_now; int c = calls; thr_yield(&T, R); if (calls != c && t_now - t - late_ns > *longest) *longest = t_now - t - late_ns; t_now += 300; } t_now += job; }
}
#define EXPECT(c) do { if (!(c)) { fprintf(stderr, "line %d: %s (%d sleeps, longest %llu ns)\n", __LINE__, #c, calls, (unsigned long long)longest); return 1; } } while (0)
int main(int argc, char **argv) {   // argv: the cap and the long cap this setting gives, in us
    uint64_t cap = strtoull(argv[1], 0, 10) * 1000, lng = strtoull(argv[2], 0, 10) * 1000, longest; (void)argc;
    t_now = 5000000000ull; late_ns = 60000;
    poll(1500000, 0, 1, &longest); EXPECT(!cap || (cap < 250000 ? calls > 0 : !calls));   // a short handoff is polled through
    T.nsvc += 5; poll(33333333, 0, 1, &longest); EXPECT(longest == cap);                  // a frame limiter's wait
    T.nsvc += 5; poll(16000000, 30000, 200, &longest); EXPECT(longest == cap);            // a worker with a job every frame, no SVC in it
    T.nsvc += 5; poll(60000000, 0, 1, &longest); EXPECT(longest == (lng ? 600000 : cap) || (lng && longest > 500000 && longest < 600000));   // at most 1% of the wait
    T.nsvc += 5; poll(1000000000, 0, 1, &longest); poll(1000000000, 0, 1, &longest); EXPECT(longest == (lng ? lng : cap));   // nothing to do: the second second of it
    if (lng == 1000000) EXPECT(calls < 1000); else if (cap == 250000 && !lng) EXPECT(calls > 3000);
    if (cap) { R[20]++; poll(1000000, 0, 1, &longest); EXPECT(calls <= 1000 && longest < 250000); }   // the loop's registers moved: a new run, polled through again
    return 0;
}
'''


@unittest.skipUnless(sys.platform.startswith('linux') and (shutil.which('cc') or shutil.which('clang')), 'Linux and a C compiler (the steps are the Linux ones)')
class GuestSleep(unittest.TestCase):
    def build(self, tmp, name, body):
        c, exe = Path(tmp) / f'{name}.c', Path(tmp) / name
        c.write_text(body, encoding='utf-8')
        r = subprocess.run([shutil.which('cc') or shutil.which('clang'), '-std=gnu11', '-O1', '-Wall', '-o', str(exe), str(c)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return exe

    def test_sleeps_end_on_time_with_few_wakes(self):
        src = csrc.read('nxnative/dm/host/hle_thread.c')
        body = HARNESS + csrc.function(src, 'static uint64_t sleep_left(uint64_t rem) {', 'hle_thread.c') + '\n' + csrc.function(src, 'static void sleep_precise(uint64_t dl) {', 'hle_thread.c') + MAIN
        env = {k: v for k, v in os.environ.items() if k != 'DM_SLEEP_STEPS'}
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.build(tmp, 'sleep', body)
            for args, e in (([], env), (['old'], {**env, 'DM_SLEEP_STEPS': '1'})):
                r = subprocess.run([str(exe), *args], env=e, capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_yields_back_off_and_an_idle_poll_further(self):
        src = csrc.read('nxnative/dm/host/hle_thread.c')
        body = HARNESS + YIELD + csrc.between(src, '#define SPIN_GAP_NS', '// Yield watchdog', 'hle_thread.c')
        body += csrc.function(src, 'static void yield_for(', 'hle_thread.c') + csrc.function(src, 'static void thr_yield(', 'hle_thread.c') + YIELD_MAIN
        env = {k: v for k, v in os.environ.items() if k != 'DM_YIELD_BACKOFF'}
        with tempfile.TemporaryDirectory() as tmp:
            exe = self.build(tmp, 'yield', body)
            for setting, cap, lng in ((None, 250, 1000), ('250:2000', 250, 0), ('100:250', 100, 0), ('250:2000:2000', 250, 2000), ('0', 0, 0)):
                with self.subTest(setting=setting):
                    r = subprocess.run([str(exe), str(cap), str(lng)], env={**env, **({'DM_YIELD_BACKOFF': setting} if setting else {})}, capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
