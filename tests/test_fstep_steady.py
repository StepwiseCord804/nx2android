"""DM_FSTEP_STEADY, the frame step's steady mode (nxnative/dm/gfx/nvn/nvn_fstep.h), with DM_GPU_TURBO=need (perf_android.c turbo_need): the real controllers
in a closed loop with a made-up phone (a GPU clock with a governor, one heat reservoir, a thermal limit and Android's thermal status). The phone's numbers are chosen to
flip as the logs did, not measured: the figures compare the controllers with each other and say nothing about a device's frame rate or temperature.
NX2A_SIM=1 prints them."""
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
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "nvn_fstep.h"
#define LOG(...) do { if (0) printf(__VA_ARGS__); } while (0)
static double t_s;   /* the simulation's clock, seconds */
static int64_t perf_now(void) { return (int64_t)(t_s * 1e9) + 1; }
static nvn_fstep fs; static nvn_fgpu fg; static uint8_t late64[64]; static unsigned nshown;
static int shown_late(void) { int m = 0; for (int i = 0; i < 64; i++) m += late64[i]; return nshown < 32 ? -1 : m; }
static int frame_held(void) { return fs.k > 1; }
static int frame_settled(void) { return !fs.settled ? 0 : fs.k == 2 ? 1 : 2; }   /* as hle_nvn.c fstep_tick stores it */
static int64_t g_gpu_mean;
TURBO_NEED
static double rnd(void) { static uint32_t x = 2463534242u; x ^= x << 13; x ^= x >> 17; x ^= x << 5; return x / 4294967296.0; }

enum { LIGHT, WARM, HEAVY, LEAVES, SILENT };   /* the scenes */
typedef struct { double drops, at60, turbo, heat, probes, back; } res;
static res phone(int scene, double steady_s) {   /* 5 minutes to warm up, then 30 counted. (once a process: turbo_need keeps its state) */
    double temp = 20, f = 0.6, gwork = 0, n60 = 0, all = 0, ton = 0, hs = 0, back = -1; int turbo = 0, hot = 0, n = 0; uint64_t u0 = 0, p0 = 0; res r = {0};
    double end = scene == LEAVES ? 420 : 2100, from = scene == LEAVES ? 0 : 300;
    fs.steady = steady_s * 60;
    while (t_s < end) {
        /* GPU work at the highest clock, ms: a slow swing (the camera, the crowd), a frame's noise */
        double mid = scene == LIGHT ? 7 : scene == HEAVY ? 21 : scene == LEAVES ? (t_s < 240 ? 20 : 6) : 12.6;
        double swing = scene == LIGHT ? 0.3 : 1.6;
        gwork = mid + swing * sin(t_s * 6.2832 / 23) + 0.8 * swing * sin(t_s * 6.2832 / 7.3) + 0.8 * (rnd() - 0.5);
        double fmax = temp < 40 || scene == LEAVES ? 1 : temp > 55 ? 0.7 : 1 - (temp - 40) * 0.02;   /* the thermal limit (LEAVES: a fan) */
        int k = fs.k ? fs.k : 1; double budget = k * 16.667;
        if (turbo) f = fmax; else { double want = gwork / (0.85 * budget); f += (want - f) / 10; if (f < 0.25) f = 0.25; if (f > fmax) f = fmax; }   /* the governor fills the frame */
        double gpu = gwork / f / 16.667, cost = gpu > 0.6 ? gpu : 0.6, shown = cost > k ? cost : k;
        double dt = shown / 60, busy = gpu / shown, power = 34 * f * f * f * (turbo ? 0.35 + 0.65 * busy : busy) + 12 / shown;   /* turbo: the clock never stops */
        temp += (20 + power - temp) * dt / 90; if (temp > 41) hot = 1; else if (temp < 37) hot = 0;
        t_s += dt; late64[nshown++ % 64] = shown > k * 1.5; g_gpu_mean = (int64_t)(g_gpu_mean ? g_gpu_mean + (gpu * 16.667e6 - g_gpu_mean) / 16 : gpu * 16.667e6);
        fs.shown_slack = k > 1 ? 0.45 : 0; fs.hot = steady_s > 0 && hot && scene != SILENT && scene != LEAVES;   /* (SILENT: a phone that limits its clocks and reports nothing) */
        int slow = nvn_fstep_gpu_slowed(&fg, gpu, k, 1, nvn_fstep_probe_phase(&fs)) && !fs.hot;
        nvn_fstep_next(&fs, shown, cost, 1, 3, 0, slow);
        if (++n % 60 == 0) turbo = turbo_need(turbo);
        if (t_s < from) { u0 = fs.ups; p0 = fs.failed; continue; }
        all += dt; n60 += fs.k == 1 ? dt : 0; ton += turbo ? dt : 0; hs += temp * dt;
        if (scene == LEAVES && t_s > 240) { if (fs.k > 1) back = -1; else if (back < 0) back = t_s - 240; }
    }
    r.drops = (double)(fs.ups - u0) * 600 / all; r.at60 = n60 / all; r.turbo = ton / all; r.heat = hs / all; r.probes = (double)(fs.failed - p0); r.back = back;
    return r;
}
/* The heavy spot of an AYN Odin 3 log (60 returns in 855 s = 42 in 10 minutes, each holding 8-13 s): hold 1 lasts 10 s after each return, then 3 late frames */
static res odin(double steady_s) {
    int at1 = 0; double n60 = 0, real = 0; uint64_t u0 = 0; res r = {0}; fs.steady = steady_s * 60;
    for (int i = 0; i < 60; i++) nvn_fstep_next(&fs, 1, 0.5, 1, 3, 0, 1);
    while (real < 7200 + 108000) {
        int k = fs.k; double w = k == 1 ? (++at1 > 600 ? 1.5 : 0.6) : 1.2, shown = w > k ? w : k;
        real += shown; if (real < 7200) u0 = fs.ups; else n60 += k == 1 ? shown : 0;
        nvn_fstep_next(&fs, shown, w, 1, 3, 0, 1); if (fs.k != 1) at1 = 0;
    }
    r.drops = (double)(fs.ups - u0) / 3; r.at60 = n60 / 108000; return r;
}
int main(int argc, char **argv) {
    assert(argc == 3); double st = atof(argv[2]);
    static const char *names[] = {"light", "warm", "heavy", "leaves", "silent"}; int s = 0;
    res r; if (!strcmp(argv[1], "odin")) r = odin(st); else { while (strcmp(argv[1], names[s])) s++; r = phone(s, st); }
    printf("%.2f %.4f %.4f %.2f %.0f %.1f\n", r.drops, r.at60, r.turbo, r.heat, r.probes, r.back); return 0;
}
'''


@unittest.skipUnless(shutil.which('cc') or shutil.which('clang'), 'a C compiler is needed')
class FstepSteady(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        src = csrc.read('nxnative/dm/android/perf_android.c')
        turbo = csrc.between(src, '#define NEED_OFF_NS', 'static int frame_held(void);', 'perf_android.c') + csrc.function(src, 'static int turbo_need(int on) {', 'perf_android.c')
        cls.tmp = tempfile.TemporaryDirectory(prefix='nx2a-fstep-steady-'); cls.addClassCleanup(cls.tmp.cleanup)
        c, cls.exe = Path(cls.tmp.name) / 'sim.c', Path(cls.tmp.name) / 'sim'
        c.write_text(HARNESS.replace('TURBO_NEED', turbo), encoding='utf-8')
        r = subprocess.run([shutil.which('cc') or shutil.which('clang'), '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', f'-I{csrc.REPO / "nxnative/dm/gfx/nvn"}', str(c), '-lm', '-o', str(cls.exe)],
                           capture_output=True, text=True)
        if r.returncode: raise AssertionError(r.stderr)

    def sim(self, scene):
        out = []
        for steady in ('0', '60'):
            r = subprocess.run([str(self.exe), scene, steady], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out.append(dict(zip(('drops', 'at60', 'turbo', 'heat', 'failed', 'back'), map(float, r.stdout.split()))))
            if os.environ.get('NX2A_SIM'):
                d = out[-1]; print(f"simulated {scene:7} steady {steady:>2} s: {d['drops']:5.1f} drops from 60 in 10 min, {d['at60']:6.1%} of the time at 60, turbo {d['turbo']:6.1%}, heat {d['heat']:.1f}, back after {d['back']:.1f} s")
        return out

    def test_a_scene_at_the_edge_settles(self):
        for scene in ('odin', 'warm', 'silent'):   # silent: without a thermal status, by the failed returns alone
            with self.subTest(scene=scene):
                off, on = self.sim(scene)
                self.assertGreater(off['drops'], 25)
                self.assertLess(on['drops'], 10)
                self.assertLess(on['at60'], off['at60'])   # the price
                if scene != 'odin': self.assertLess(on['turbo'], 0.5 * off['turbo'])

    def test_the_turbo_does_not_stay_on_for_a_scene_that_never_fits(self):
        off, on = self.sim('heavy')
        self.assertGreater(off['turbo'], 0.99)
        self.assertLess(on['turbo'], 0.15)
        self.assertEqual((off['drops'], on['drops']), (0, 0))

    def test_a_light_scene_is_untouched_and_60_comes_back(self):
        off, on = self.sim('light')
        self.assertEqual(off, on)
        off, on = self.sim('leaves')   # settled in a heavy place, then a light one: at the latest when the settle ends
        self.assertGreater(on['back'], 0)
        self.assertLess(on['back'], 70)


if __name__ == '__main__':
    unittest.main()
