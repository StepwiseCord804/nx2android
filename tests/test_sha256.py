"""The Android port's SHA-256 (nxnative/dm/android/compat/sha256.c): the digests hashlib gives, on the C rounds and, on an arm64 machine, on the CPU's SHA-256 instructions; if
those ever gave a wrong digest, the start-up check goes back to the C rounds (a wrong shader key would find no shader)."""
from pathlib import Path
import hashlib
import platform
import random
import shutil
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parent.parent
COMPAT = REPO / 'nxnative/dm/android/compat'
ARM64 = platform.machine().lower() in ('arm64', 'aarch64')
# stdin: messages as "u32 length, u32 update size, bytes" in native order; stdout: a digest each.
MAIN = r'''
#include <stdio.h>
#include <stdlib.h>
#include SHA_C
int main(int argc, char **argv) {
    (void)argc;
    FILE *in = fopen(argv[1], "rb"), *out = fopen(argv[2], "wb"); uint32_t h[2];
    if (!in || !out) return 2;
    while (fread(h, 4, 2, in) == 2) {
        uint8_t *m = malloc(h[0] + 1), md[32]; if (fread(m, 1, h[0], in) != h[0]) return 3;
        CC_SHA256_CTX c; CC_SHA256_Init(&c); for (uint32_t p = 0; p < h[0]; p += h[1]) CC_SHA256_Update(&c, m + p, h[0] - p < h[1] ? h[0] - p : h[1]);
        CC_SHA256_Final(md, &c); fwrite(md, 1, 32, out); free(m);
    }
#if defined(__aarch64__)
    printf("instructions %d\n", has_ce());
#endif
    return fclose(out) != 0;
}
'''


class Sha256(unittest.TestCase):
    def digests(self, source, msgs):
        cc = shutil.which('cc')
        if not cc: raise unittest.SkipTest('a C compiler is required')
        with tempfile.TemporaryDirectory() as d:
            t = Path(d); (t / 'sha_cut.c').write_text(source, encoding='utf-8'); (t / 'main.c').write_text(MAIN, encoding='utf-8'); exe = t / 'sha'
            r = subprocess.run([cc, '-O2', '-w', '-DSHA_C="sha_cut.c"', f'-I{t}', f'-I{COMPAT / "include"}', '-o', str(exe), str(t / 'main.c')], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr[-3000:])
            (t / 'in').write_bytes(b''.join(len(m).to_bytes(4, 'little') + k.to_bytes(4, 'little') + m for m, k in msgs))
            r = subprocess.run([str(exe), str(t / 'in'), str(t / 'out')], capture_output=True, text=True, timeout=60); self.assertEqual(r.returncode, 0)
            b = (t / 'out').read_bytes()
        return [b[i:i + 32] for i in range(0, len(b), 32)], 'instructions 1' in r.stdout

    def test_digests(self):
        rnd = random.Random(1); msgs = [(b'', 1), (b'abc', 1)]
        for n in (55, 56, 63, 64, 65, 119, 120, 127, 128, 129, 0x880, 5000, 100000): msgs += [(rnd.randbytes(n), k) for k in (1, 7, 64, 100, 0x880, n)]
        want = [hashlib.sha256(m).digest() for m, _ in msgs]
        src = (COMPAT / 'sha256.c').read_text(encoding='utf-8')
        got, hw = self.digests(src, msgs)
        self.assertEqual(got, want)
        if ARM64: self.assertTrue(hw, 'this arm64 machine did not use its SHA-256 instructions')
        step = '#define ROUNDS(w, i) do { uint32x4_t k = vaddq_u32('   # broken instructions: found out, not used
        self.assertIn(step, src)
        got, hw = self.digests(src.replace(step, '#define ROUNDS(w, i) do { uint32x4_t k = veorq_u32('), msgs)
        self.assertEqual(got, want); self.assertFalse(hw)


if __name__ == '__main__':
    unittest.main()
