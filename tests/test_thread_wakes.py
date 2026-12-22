"""hle_thread.c's wakes (nxnative/dm/host): a woken thread's signal goes out after the SVC layer's lock G is let go, no wake is lost, and waiters are woken in
kernel order. The real file runs on host threads (Linux only: it is built with the Android port's Darwin headers)."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
DM = REPO / 'nxnative/dm'
# the file reads register contexts in its pause handler, which no test runs
DM_UC = '''#pragma once
#include <ucontext.h>
#include <mach/mach.h>
static struct __darwin_arm_thread_state64 dm_stub_ss; static __uint128_t dm_stub_v[32];
#define DM_UC_SS(uc) ((void)(uc), &dm_stub_ss)
#define DM_UC_V(uc) (dm_stub_v)
#define DM_UC_FPSR(uc) 0
#define DM_UC_FPCR(uc) 0
'''


@unittest.skipUnless(sys.platform == 'linux', 'futexes and the Android port\'s headers: Linux only')
class ThreadWakes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc: raise unittest.SkipTest('a C compiler is required')
        cls.tmp = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.tmp.cleanup); t = Path(cls.tmp.name)
        (t / 'hle_thread.c').write_text((DM / 'host/hle_thread.c').read_text(encoding='utf-8'), encoding='utf-8')   # beside the stub dm_uc.h, which "" finds first
        (t / 'dm_uc.h').write_text(DM_UC, encoding='utf-8')
        (t / 'game_profile.h').write_text('#define DM_GAME_CORE_PREEMPT 0\n', encoding='utf-8')
        cls.exe = t / 'wakes'
        r = subprocess.run([cc, '-O1', '-g', '-w', '-D_GNU_SOURCE', '-DDM_ANDROID=1', f'-DHLE_THREAD_C="{t / "hle_thread.c"}"', f'-I{t}', f'-I{DM / "android/compat/include"}',
                            f'-I{DM / "host"}', '-o', str(cls.exe), str(REPO / 'tests/thread_wakes_harness.c'), '-lpthread'], capture_output=True, text=True)
        if r.returncode: raise AssertionError(r.stderr[-6000:])

    def run_it(self, *args, spin, late='1'):
        r = subprocess.run([str(self.exe), *args], capture_output=True, text=True, timeout=120, env={**os.environ, 'DM_SVC_SPIN': spin, 'DM_SVC_WAKE_LATE': late})
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])

    def test_signals_go_out_after_the_lock(self):
        for spin in '10': self.run_it(spin=spin)

    def test_switched_off(self):   # DM_SVC_WAKE_LATE=0: under it, as before
        for spin in '10': self.run_it(spin=spin, late='0')
        self.run_it('stress', spin='1', late='0')

    def test_no_wake_is_lost(self):
        for spin in '10': self.run_it('stress', spin=spin)


if __name__ == '__main__':
    unittest.main()
