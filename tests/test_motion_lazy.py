"""The device's motion sensors stay off until the game uses its six-axis sensor (front_android.c shake_sensor, dm_motion_wanted; hle_hid.c six_used), and never run
in the background. Cut from the sources and linked as two files, so the front end's dm_motion_wanted takes the place of the host's empty one."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402

COMMON = r'''
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define LOG(...) ((void)0)
'''
HID_HEAD = COMMON + r'''
void dm_motion_wanted(void);
#define HLE_FORCE(sym, doc, ret, name, ...) ret name(__VA_ARGS__)
typedef struct { int x; } SixAxisState; enum { SIX_PERIOD_NS = 5000000 };
static pthread_mutex_t g_mo_mu = PTHREAD_MUTEX_INITIALIZER;
static uint64_t guest_ns(void) { return 1000000000; }
static uint32_t style_of(uint32_t id) { (void)id; return 1u << 3; }
static int player_of(uint32_t id) { return (int)id; }
static int shaking(uint64_t t) { (void)t; return 0; }
static int mo_moving(void) { return 0; }
static void six_sample(SixAxisState *s, int64_t samp, int shakes) { (void)samp; s->x = shakes; }
'''
FRONT_HEAD = COMMON + r'''
typedef int ASensor, ASensorEventQueue, ALooper;
static int rate[2], nreg, nwake;   // 0 accelerometer, 1 gyroscope: the period registered, 0 off
static ASensor sens[2];
static int ASensorEventQueue_registerSensor(ASensorEventQueue *q, const ASensor *s, int us, int64_t lat) { (void)q; (void)lat; rate[s - sens] = us; nreg++; return 0; }
static int ASensorEventQueue_disableSensor(ASensorEventQueue *q, const ASensor *s) { (void)q; rate[s - sens] = 0; return 0; }
static void ALooper_wake(ALooper *l) { (void)l; nwake++; }
static ALooper *g_ilooper; static _Atomic int g_bg;
'''
MAIN = r'''
void h_hid_SixStart(const uint32_t *h); int h_hid_SixStates(void *o, int n, const uint32_t *h); void h_hid_SixState(void *s, const uint32_t *h); unsigned h_hid_SixRest(const uint32_t *h);
static void input_loop(void) { if (atomic_exchange(&g_six_new, 0)) shake_sensor(1); }   // input_thread, once it wakes
#define CHECK(c) do { if (!(c)) { fprintf(stderr, "line %d: %s (accelerometer %d, gyroscope %d, %d wakes)\n", __LINE__, #c, rate[0], rate[1], nwake); return 1; } } while (0)
#define IS(a, g) CHECK(rate[0] == (a) && rate[1] == (g))
int main(int argc, char **argv) {
    int how = atoi(argv[1]), lazy = atoi(argv[2]), gyro = atoi(argv[3]), acc = gyro ? 5000 : 16667, early = argc > 4;
    ALooper loop; ASensorEventQueue q; uint32_t h = 3; int st[8];
    #define USE() do { if (how == 0) h_hid_SixStart(&h); else if (how == 1) h_hid_SixStates(st, 2, &h); else if (how == 2) h_hid_SixState(st, &h); else h_hid_SixRest(&h); } while (0)
    if (early) { USE(); CHECK(!nwake); }                    // the game asks before the input thread has its looper
    g_ilooper = &loop; g_accel = &sens[0]; if (gyro) g_gyro = &sens[1];
    shake_sensor(1); IS(0, 0);                              // no event queue yet
    g_sq = &q; shake_sensor(1);                             // shake_start's end
    if (early || !lazy) IS(acc, gyro ? 5000 : 0); else IS(0, 0);
    atomic_store(&g_bg, 1); shake_sensor(0); IS(0, 0);      // to the background and back
    atomic_store(&g_bg, 0); shake_sensor(1);
    if (early || !lazy) IS(acc, gyro ? 5000 : 0); else IS(0, 0);
    atomic_store(&g_bg, 1); shake_sensor(0);
    USE(); USE(); CHECK(nwake == !early); input_loop(); IS(0, 0);   // first used while in the background: still off there
    atomic_store(&g_bg, 0); shake_sensor(1); IS(acc, gyro ? 5000 : 0);
    int n = nreg; shake_sensor(1); input_loop(); CHECK(nreg == n);  // on already: not registered again
    return 0;
}
'''


@unittest.skipUnless(sys.platform.startswith('linux') and (shutil.which('cc') or shutil.which('clang')), 'Linux and a C compiler (weak symbols as on Android)')
class MotionLazy(unittest.TestCase):
    def test_sensors_follow_the_game(self):
        hid, front = csrc.read('nxnative/dm/host/hle_hid.c'), csrc.read('nxnative/dm/android/front_android.c')
        h = HID_HEAD + csrc.between(hid, '__attribute__((weak)) void dm_motion_wanted', '// DM_CTL "motion', 'hle_hid.c')
        i = h.index('HLE_FORCE("_ZN2nn3hid23GetSixAxisSensorHandles'); h = h[:i] + h[h.index('HLE_FORCE("_ZN2nn3hid18StartSixAxisSensor'):]   # (the handles need the npad styles)
        h += csrc.between(hid, 'HLE_FORCE("_ZN2nn3hid21GetSixAxisSensorStateE', "// The console's own six-axis sensor", 'hle_hid.c')
        f = FRONT_HEAD + csrc.between(front, 'static ASensorEventQueue *g_sq;', 'static JNIEnv *g_ienv', 'front_android.c') + MAIN
        env = {k: v for k, v in os.environ.items() if k != 'DM_MOTION_LAZY'}
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp); (t / 'hid.c').write_text(h, encoding='utf-8'); (t / 'front.c').write_text(f, encoding='utf-8')
            r = subprocess.run([shutil.which('cc') or shutil.which('clang'), '-std=gnu11', '-O1', '-Wall', '-Wno-unused', '-o', str(t / 'm'), str(t / 'hid.c'), str(t / 'front.c'), '-lpthread'], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            for how in range(4):
                for lazy in (1, 0):
                    for gyro in (1, 0):
                        for early in ([], ['early']):
                            with self.subTest(how=how, lazy=lazy, gyro=gyro, early=bool(early)):
                                r = subprocess.run([str(t / 'm'), str(how), str(lazy), str(gyro), *early], env=env if lazy else {**env, 'DM_MOTION_LAZY': '0'}, capture_output=True, text=True)
                                self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == '__main__':
    unittest.main()
