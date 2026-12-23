"""Packed RomFS files (porter/romfs_pack.py) read back by the host (nxnative/dm/host/hle_fs.c zf_*): every read gives the original file's bytes, length and errors, on several threads
and with or without the helper threads (DM_ROMFS_ZSTD_THREADS); a block read in small pieces is decompressed once."""
from pathlib import Path
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fs_read_only import build   # noqa: E402
from porter import romfs_pack as R    # noqa: E402

Z = R.zstd_mod()


@unittest.skipUnless(sys.platform == 'linux', "the Android port's headers: Linux only")
@unittest.skipUnless(Z, 'no compression.zstd (Python 3.14+) or backports.zstd')
class PackedReads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.tmp.cleanup); t = Path(cls.tmp.name)
        cls.exe = build(t, 'fs_packed_harness.c', '-O2'); cls.root = t
        (t / 'rom').mkdir(); (t / 'raw').mkdir(); rnd = random.Random(3)
        text = b''.join(b'card %d power %d\n' % (i, rnd.randrange(1 << 16)) for i in range(160000))
        zeros = bytes(R.BLOCK)
        files = {'text.bin': text, 'mixed.bin': text[:R.BLOCK * 3] + rnd.randbytes(R.BLOCK) + text[:R.BLOCK * 4 + 77], 'exact.bin': text[5:5 + R.BLOCK * 6], 'bad.bin': text[:R.BLOCK * 6]}   # mixed: a block stored as it is
        for name, data in files.items():
            packed = R.pack_bytes(data, Z)
            if packed is None: raise AssertionError(f'{name} did not pack')
            if name == 'bad.bin':
                offs = struct.unpack_from('<3Q', packed, R.HDR.size); packed = packed[:offs[1]] + zeros[:offs[2] - offs[1]] + packed[offs[2]:]
            (t / 'rom' / name).write_bytes(packed); (t / 'raw' / name).write_bytes(data)
        for d in ('rom', 'raw'): (t / d / 'small.txt').write_bytes(b'not packed')

    def run_it(self, check, **env):
        base = {k: v for k, v in os.environ.items() if not k.startswith('DM_')}
        r = subprocess.run([str(self.exe), str(self.root), check], capture_output=True, text=True, timeout=120, env={**base, **env})
        self.assertEqual(r.returncode, 0, '\n'.join(l for l in r.stderr.splitlines() if 'FAILED' in l)[:3000] or r.stderr[-2000:])

    def test_reads(self):
        for n in ('0', '2', '5'): self.run_it('reads', DM_ROMFS_ZSTD_THREADS=n)

    def test_small_reads_decompress_a_block_once(self): self.run_it('cached')

    def test_a_block_that_does_not_decompress(self):
        for n in '02': self.run_it('broken', DM_ROMFS_ZSTD_THREADS=n)


if __name__ == '__main__':
    unittest.main()
