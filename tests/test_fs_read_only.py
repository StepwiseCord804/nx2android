"""hle_fs.c (nxnative/dm/host): the RomFS and other read-only mounts have a lock of their own (DM_FS_RO_FAST), so opening, listing and asking about their files never waits for
a save commit; every answer is the same with it off. The real file runs on host threads (Linux only: it is built with the Android port's Darwin headers)."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc              # noqa: E402

REPO = Path(__file__).resolve().parent.parent
DM = REPO / 'nxnative/dm'


def build(tmp, harness, *flags):
    """tests/<harness> with hle_fs.c and the Android port's clonefile / renamex_np, as an Android build (packed RomFS files too)"""
    cc = shutil.which('cc') or shutil.which('clang')
    if not cc: raise unittest.SkipTest('a C compiler is required')
    t = Path(tmp)
    (t / 'game_profile.h').write_text('#define DM_GAME_PROGRAM_ID 1\n', encoding='utf-8')
    (t / 'compat_cut.c').write_text(csrc.between(csrc.read('nxnative/dm/android/compat/darwin_compat.c'), '// ---------------- clonefile / renamex_np', '// ---------------- sysctl'), encoding='utf-8')
    exe = t / Path(harness).stem
    r = subprocess.run([cc, '-O1', '-g', '-w', '-D_GNU_SOURCE', '-DDM_ANDROID=1', '-D__ANDROID__', f'-DHLE_FS_C="{DM / "host/hle_fs.c"}"', f'-DFS_COMPAT_C="{t / "compat_cut.c"}"', f'-I{t}',
                        f'-I{DM / "android/compat/include"}', f'-I{DM / "host"}', f'-I{DM / "android"}', f'-I{DM / "third_party/zstd"}', *flags, '-o', str(exe), str(REPO / 'tests' / harness),
                        str(DM / 'third_party/zstd/zstddeclib.c'), '-lpthread'], capture_output=True, text=True)
    if r.returncode: raise AssertionError(r.stderr[-6000:])
    return exe


@unittest.skipUnless(sys.platform == 'linux', "the Android port's headers: Linux only")
class ReadOnlyMounts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.tmp.cleanup)
        cls.exe = build(cls.tmp.name, 'fs_harness.c')

    def run_it(self, *args, **env):
        with tempfile.TemporaryDirectory() as w:
            base = {k: v for k, v in os.environ.items() if not k.startswith('DM_')}
            r = subprocess.run([str(self.exe), w, *args], capture_output=True, text=True, timeout=120, env={**base, **env})
        self.assertEqual(r.returncode, 0, '\n'.join(l for l in r.stderr.splitlines() if 'FAILED' in l)[:3000] or r.stderr[-2000:])

    def test_results_are_the_same_on_and_off(self):
        for env in ({}, {'DM_FS_RO_FAST': '0'}, {'DM_FS_RO_DIRFD': '1'}, {'DM_FS_RO_DIRCOUNT_ONCE': '0'}): self.run_it('results', **env)

    def test_romfs_does_not_wait_for_a_save_commit(self):
        self.run_it('commit', '1')
        self.run_it('commit', '0', DM_FS_RO_FAST='0')   # switched off: it waits, as before

    def test_loaders_a_saver_and_mounts_at_once(self):
        for env in ({}, {'DM_FS_RO_FAST': '0'}, {'DM_FS_RO_DIRFD': '1'}): self.run_it('stress', **env)


if __name__ == '__main__':
    unittest.main()
