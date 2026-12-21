"""DM_GPU_TURBO=need and DM_PIN_REPLAY=need (nxnative/dm/android/perf_android.c turbo_need, replay_need, pin_set): the turbo and the prime cores only
while a game needs them. The functions are cut from the source and run against stubbed clocks, frame states and core lists."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402


@unittest.skipUnless(sys.platform.startswith('linux') and (shutil.which('cc') or shutil.which('clang')), 'Linux and a C compiler (sched_setaffinity, cpu_set_t)')
class PerfNeed(unittest.TestCase):
    def test_turbo_and_pinning_follow_need(self):
        src = csrc.read('nxnative/dm/android/perf_android.c')
        need_off = csrc.between(src, '#define NEED_OFF_NS', 'static int frame_held(void);', 'perf_android.c')
        turbo = csrc.function(src, 'static int turbo_need(int on) {', 'perf_android.c')
        pin_defs = csrc.between(src, '#define PIN_ON_NS', 'static int64_t g_replay_mean;', 'perf_android.c')
        replay = csrc.function(src, 'static void replay_need(void) {', 'perf_android.c')
        harness = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
static int nlog;
#define LOG(...) do { nlog++; if (getenv("V")) { printf(__VA_ARGS__); printf("\n"); } } while (0)
#include <stdlib.h>
static int64_t t_now; static int64_t perf_now(void) { return t_now; }
static int late_n, held_n; static int shown_late(void) { return late_n; } static int frame_held(void) { return held_n; }
static int settled_n; static int frame_settled(void) { return settled_n; }
static int64_t g_gpu_mean;
''' + need_off + '\n' + turbo + r'''
static int64_t g_replay_mean;
static int pins[64], npins, pin_result; static long pin_hi = 4320;
static int pin_set(int which, char *l, size_t ln, long *hi) { pins[npins++] = which; snprintf(l, ln, which ? " 6 7" : " 0 1 2 3 4 5 6 7"); *hi = pin_hi; if (pin_result == -1) errno = EINVAL; return pin_result; }
''' + pin_defs + replay + r'''
static void calls(int n) { for (int i = 0; i < n; i++) replay_need(); }
#define S 1000000000ll
int main(void) {
    /* turbo: off while the game is at its target and nothing is late */
    t_now = 1 * S; assert(turbo_need(0) == 0);
    /* the frame step holds frames below the cap: on, though no frame is late */
    held_n = 1; assert(turbo_need(0) == 1);
    /* at the target again with room at the highest clock: kept on for its hold (10 s) */
    held_n = 0; g_gpu_mean = 9000000; t_now = 5 * S; assert(turbo_need(1) == 1);
    t_now = 12 * S; assert(turbo_need(1) == 0);
    /* late frames alone also turn it on; back on within 30 s doubles the hold to 20 s */
    late_n = 4; t_now = 20 * S; assert(turbo_need(0) == 1);
    late_n = 0; t_now = 35 * S; assert(turbo_need(1) == 1);   /* 15 s: still within the 20 s hold */
    t_now = 41 * S; assert(turbo_need(1) == 0);
    /* a GPU at the highest clock without room (over 70% of a 60 fps frame) keeps it on */
    held_n = 1; t_now = 100 * S; assert(turbo_need(0) == 1);
    held_n = 0; g_gpu_mean = 13000000; t_now = 200 * S; assert(turbo_need(1) == 1);
    /* still held below the target keeps it on, room or not */
    g_gpu_mean = 9000000; held_n = 1; assert(turbo_need(1) == 1);
    /* any late frame keeps it on, held or not */
    held_n = 0; late_n = 1; assert(turbo_need(1) == 1);
    late_n = 0; assert(turbo_need(1) == 0);
    /* the limit was lowered by a fifth at the quick return above (11.7 -> 9.36 ms): 10 ms no longer turns it off */
    held_n = 1; t_now = 260 * S; assert(turbo_need(0) == 1);   /* 60 s after the last off: no further lowering */
    held_n = 0; g_gpu_mean = 10000000; t_now = 400 * S; assert(turbo_need(1) == 1);
    g_gpu_mean = 9000000; assert(turbo_need(1) == 0);
    /* back within 30 s: lowered again (7.49 ms), and never under 6 ms however often */
    held_n = 1; t_now = 410 * S; assert(turbo_need(0) == 1);
    held_n = 0; g_gpu_mean = 8000000; t_now = 1000 * S; assert(turbo_need(1) == 1);
    for (int i = 0; i < 6; i++) { g_gpu_mean = 5900000; t_now += 400 * S; assert(turbo_need(1) == 0); held_n = 1; t_now += 1 * S; assert(turbo_need(0) == 1); held_n = 0; }
    g_gpu_mean = 6100000; t_now += 400 * S; assert(turbo_need(1) == 1);
    /* settled below the target (DM_FSTEP_STEADY): held is no reason; off under twice the limit (the limit is at its 6 ms floor here), though never while frames are late */
    held_n = settled_n = 1; g_gpu_mean = 12100000; t_now += 400 * S; assert(turbo_need(1) == 1);
    g_gpu_mean = 11900000; late_n = 1; assert(turbo_need(1) == 1);
    late_n = 0; assert(turbo_need(1) == 0); assert(turbo_need(0) == 0);
    /* held further down than settled, or late frames: on */
    settled_n = 2; assert(turbo_need(0) == 1); settled_n = 1; t_now += 400 * S; assert(turbo_need(1) == 0);
    late_n = 4; t_now += 100 * S; assert(turbo_need(0) == 1); late_n = 0; t_now += 400 * S; assert(turbo_need(1) == 0);
    /* the settle ends: on for the next return */
    settled_n = 0; t_now += 1 * S; assert(turbo_need(0) == 1);

    /* pinning: looked at every 60 calls; nothing while the replay time is not known */
    t_now = 300 * S; calls(60); assert(npins == 0);
    /* a fast replay (Odin 3: 5 ms) stays on every core */
    g_replay_mean = 5000000; calls(600); assert(npins == 0);
    /* over 9 ms: the prime cores */
    g_replay_mean = 10000000; calls(60); assert(npins == 1 && pins[0] == 1);
    /* under 6 ms, but within 20 s of the change: kept */
    g_replay_mean = 5000000; t_now = 310 * S; calls(60); assert(npins == 1);
    /* past the 20 s but not under 6 ms (just over it, and a little under the pin's 9): kept there */
    g_replay_mean = 6100000; t_now = 330 * S; calls(600); assert(npins == 1);
    /* under 6 ms after the 20 s: every core again */
    g_replay_mean = 5000000; t_now = 340 * S; calls(60); assert(npins == 2 && pins[1] == 0);
    /* back over 9 ms within 60 s of going off: pinned again, now kept 40 s and only back under 4.8 ms (the prime cores alone brought it under 6) */
    g_replay_mean = 9500000; t_now = 360 * S; calls(60); assert(npins == 3 && pins[2] == 1);
    g_replay_mean = 5500000; t_now = 380 * S; calls(60); assert(npins == 3);   /* 5.5 ms: under the old 6, not under 4.8 */
    g_replay_mean = 4500000; t_now = 395 * S; calls(60); assert(npins == 3);   /* under 4.8, but within the 40 s */
    t_now = 401 * S; calls(60); assert(npins == 4 && pins[3] == 0);
    /* back again within 60 s, many times: the limit never goes under 3 ms, the time kept never over 5 min */
    for (int k = 0; k < 8; k++) { g_replay_mean = 9500000; t_now += 1 * S; calls(60); g_replay_mean = 2900000; t_now += 301 * S; calls(60); }
    int np = npins; g_replay_mean = 9500000; t_now += 1 * S; calls(60); assert(npins == np + 1);
    g_replay_mean = 3100000; t_now += 400 * S; calls(60); assert(npins == np + 1);   /* 3.1 ms: not under the 3 ms floor */
    g_replay_mean = 2900000; calls(60); assert(npins == np + 2);
    /* refused: logged once, tried again at the next look */
    np = npins; pin_result = -1; g_replay_mean = 12000000; int l0 = nlog; calls(120); assert(npins == np + 2 && nlog == l0 + 1);
    pin_result = 0; calls(60); assert(npins == np + 3 && pins[np + 2] == 1);
    puts("ok"); return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a-perf-need-') as tmp:
            c, exe = Path(tmp) / 'test.c', Path(tmp) / 'test'
            c.write_text(harness, encoding='utf-8')
            cc = shutil.which('cc') or shutil.which('clang')
            r = subprocess.run([cc, '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_no_turbo_while_the_game_is_held(self):
        """dm_perf_gpu_hold: the pause menu, a text entry and the background give the clock control back, and the turbo returns with the game"""
        src = csrc.read('nxnative/dm/android/perf_android.c')
        state = csrc.between(src, 'static pthread_mutex_t g_turbo_mu', 'static int turbo_set(int want) {', 'perf_android.c')
        code = ''.join(csrc.function(src, h, 'perf_android.c') for h in ('static void gpu_turbo(void) {', 'void dm_perf_gpu_release(void) {', 'void dm_perf_gpu_hold(int on) {'))
        harness = r'''
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
static int mode = 1, need, hw = -1, refuse; static int dm_pacing_turbo(void) { return mode; }
static int turbo_auto(int on) { (void)on; return need; } static int turbo_need(int on) { (void)on; return need; }
''' + state + r'''
static int turbo_set(int want) { if (refuse) { errno = EPERM; return -1; } hw = want; return 0; }
''' + code + r'''
int main(void) {
    gpu_turbo(); assert(hw == 1);
    dm_perf_gpu_hold(1); assert(hw == 0);                       /* the pause menu opens */
    gpu_turbo(); assert(hw == 0 && !g_turbo_on);                /* a present still in progress does not set it again */
    dm_perf_gpu_release(); dm_perf_gpu_hold(1); assert(hw == 0);   /* the app goes to the background with the menu open */
    dm_perf_gpu_hold(0); assert(hw == 1 && g_turbo_on);         /* the game runs on: at once */
    gpu_turbo(); assert(hw == 1);
    mode = 3; need = 0; gpu_turbo(); assert(hw == 0);           /* a game that did not have it when held does not get it back */
    dm_perf_gpu_hold(1); dm_perf_gpu_hold(0); assert(hw == 0);
    need = 1; gpu_turbo(); assert(hw == 1);
    dm_perf_gpu_hold(1); mode = 0; dm_perf_gpu_hold(0); assert(hw == 0);   /* DM_GPU_TURBO=0 while held (live) */
    mode = 1; gpu_turbo(); assert(hw == 1);
    refuse = 1; dm_perf_gpu_hold(1); assert(g_turbo_on);        /* refused: it is still on, and known to be */
    refuse = 0; dm_perf_gpu_hold(0); dm_perf_gpu_release(); assert(hw == 0);
    puts("ok"); return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a-turbo-hold-') as tmp:
            c, exe = Path(tmp) / 'test.c', Path(tmp) / 'test'
            c.write_text(harness, encoding='utf-8')
            cc = shutil.which('cc') or shutil.which('clang')
            r = subprocess.run([cc, '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe), '-pthread'], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        front = csrc.read('nxnative/dm/android/front_android.c')
        self.assertIn('dm_perf_gpu_hold(want)', csrc.function(front, 'static void hold_sync(void) {', 'front_android.c'))

    def test_pin_set_picks_the_cores(self):
        """pin_set itself on this machine: every core always works; prime and big say when the clocks are unknown or alike"""
        src = csrc.read('nxnative/dm/android/perf_android.c')
        pin_set = csrc.function(src, 'static int pin_set(int which, char *l, size_t ln, long *hi) {', 'perf_android.c')
        harness = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <sched.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
''' + pin_set + r'''
int main(void) {
    char l[160]; long hi = -1;
    assert(pin_set(0, l, sizeof l, &hi) == 0 && strlen(l) > 0);   /* every core: allowed to any thread */
    int r = pin_set(1, l, sizeof l, &hi); assert(r == 0 || r == -2 || r == -1);
    assert(pin_set(0, l, sizeof l, &hi) == 0);
    char small[4]; assert(pin_set(0, small, sizeof small, &hi) == 0 && strlen(small) < sizeof small);   /* the list is cut, never overrun */
    puts("ok"); return 0;
}
'''
        with tempfile.TemporaryDirectory(prefix='nx2a-pin-set-') as tmp:
            c, exe = Path(tmp) / 'test.c', Path(tmp) / 'test'
            c.write_text(harness, encoding='utf-8')
            cc = shutil.which('cc') or shutil.which('clang')
            r = subprocess.run([cc, '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
