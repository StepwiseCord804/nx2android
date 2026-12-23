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


if __name__ == '__main__':
    unittest.main()
