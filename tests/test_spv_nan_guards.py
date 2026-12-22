"""gfx_vk_shader.c spv_nan_guards (quirk nan_guard off): the isnan compares and selects that the exporter (spv_precise.py) writes before each NMin / NMax /
NClamp are dropped, in place, so the instruction takes its operands as the translator wrote them. The exporter's own output must come back as its input with
the NaN-aware opcodes. Left alone: a select whose value for a NaN is not what the instruction gives, a guard on NClamp's bounds, FMin, instructions of another
extended set, malformed modules. Kept in part: a guard something else reads too. Every rewritten module is run with NaN, infinite and ordinary operands and
must give what the guarded one gives. With DM_VK_TEX_NAN_GUARD=0 the translator's guard of a sampled texture's coordinates, isnan(uv) ? 0 : uv, is dropped
too, for every sample and gather and for one coordinate as for two; a fetch and a guard with another value stay."""
import math
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'nxnative/dm/android/tools')]
import csrc  # noqa: E402
import spv_precise  # noqa: E402

HARNESS = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
@FN@
@ARRAYS@
static void run(const char *name, const uint32_t *w, uint32_t nw, int what) {   // an exact-size copy: ASan sees a word past it
    uint32_t *c = malloc((size_t)nw * 4), sites = 0, coords = 0; memcpy(c, w, (size_t)nw * 4);
    uint32_t n = spv_nan_guards(c, nw, what, &sites, &coords);
    printf("%s%d %u %u", name, what, sites, coords); for (uint32_t i = 0; i < n; i++) printf(" %x", c[i]);
    printf("\n"); free(c);
}
int main(void) {
@RUNS@
    return 0;
}
'''

VOID, FNTY, FLOAT, BOOL, GLSL, OTHER, MAIN, LABEL, C0, C1, C5, A, B, C = range(1, 15)
BOUND = 60
FMIN, FMAX, FCLAMP, NMIN, NMAX, NCLAMP = 37, 40, 43, 79, 80, 81


def op(code, *args):
    return [(len(args) + 1) << 16 | code, *args]


def lit(s):
    b = s.encode() + bytes(4 - len(s) % 4)
    return list(struct.unpack(f'<{len(b) // 4}I', b))


def module(body, imports=((GLSL, 'GLSL.std.450'),)):
    """A compute shader over three undefined floats %A, %B, %C and the constants 0, 1 and 5"""
    w = [0x07230203, 0x00010300, 0, BOUND, 0, *op(17, 1)]
    for i, name in imports:
        w += op(11, i, *lit(name))
    w += op(14, 0, 1) + op(15, 5, MAIN, *lit('main')) + op(16, MAIN, 17, 1, 1, 1)
    w += op(19, VOID) + op(33, FNTY, VOID) + op(22, FLOAT, 32) + op(20, BOOL)
    w += op(43, FLOAT, C0, 0) + op(43, FLOAT, C1, 0x3F800000) + op(43, FLOAT, C5, 0x40A00000)
    return w + op(54, VOID, MAIN, 0, FNTY) + op(248, LABEL) + op(1, FLOAT, A) + op(1, FLOAT, B) + op(1, FLOAT, C) + body + op(253) + op(56)


def ext(r, fn, *a, s=GLSL):
    return op(12, FLOAT, r, s, fn, *a)


def guard(n, r, x, y):   # %r = isnan(x) ? y : x, the compare as %n
    return op(156, BOOL, n, x) + op(169, FLOAT, r, n, y, x)


def mul(r, a, b):
    return op(133, FLOAT, r, a, b)


SAT = guard(20, 21, A, C0) + ext(30, NCLAMP, 21, C0, C1)
BOTH = guard(22, 23, A, B) + guard(24, 25, B, A) + ext(31, NMIN, 23, 25)
ONE = guard(26, 27, C, C5) + ext(32, NMAX, 27, C5)
OTHER_VALUE = guard(20, 21, A, C5) + ext(30, NCLAMP, 21, C0, C1) + guard(22, 23, A, C1) + ext(31, NMAX, 23, B)
BOUNDS = guard(20, 21, B, C0) + ext(30, NCLAMP, A, 21, C1)
FORMS = guard(20, 21, A, B) + ext(30, FMIN, 21, B)
SWAPPED = op(156, BOOL, 20, A) + op(169, FLOAT, 21, 20, A, C0) + ext(30, NMAX, 21, C0)   # isnan(a) ? a : 0 is not a guard
CASES = [   # name, module, the rewritten module (None: unchanged), operands changed
    ('saturate', module(SAT), module(ext(30, NCLAMP, A, C0, C1)), 1),
    ('both', module(BOTH), module(ext(31, NMIN, A, B)), 2),
    ('all', module(SAT + BOTH + ONE), module(ext(30, NCLAMP, A, C0, C1) + ext(31, NMIN, A, B) + ext(32, NMAX, C, C5)), 4),
    ('select_read_too', module(SAT + mul(33, 21, C5)), module(guard(20, 21, A, C0) + ext(30, NCLAMP, A, C0, C1) + mul(33, 21, C5)), 1),
    ('compare_read_too', module(SAT + op(169, FLOAT, 33, 20, C5, B)), module(op(156, BOOL, 20, A) + ext(30, NCLAMP, A, C0, C1) + op(169, FLOAT, 33, 20, C5, B)), 1),
    ('nop_kept', module(op(0) + SAT + op(0)), module(op(0) + ext(30, NCLAMP, A, C0, C1) + op(0)), 1),
    ('other_value', module(OTHER_VALUE), None, 0),
    ('bounds', module(BOUNDS), None, 0),
    ('old_forms', module(FORMS), None, 0),
    ('swapped', module(SWAPPED), None, 0),
    ('plain', module(ext(30, NCLAMP, A, C0, C1) + ext(31, NMIN, A, B)), None, 0),
    ('other_set', module(guard(20, 21, A, C0) + ext(30, NCLAMP, 21, C0, C1, s=OTHER), imports=((GLSL, 'GLSL.std.450'), (OTHER, 'OpenCL.std'))), None, 0),
    ('no_set', module(guard(20, 21, A, C0), imports=()), None, 0),
    ('truncated', module(SAT) + [8 << 16 | 12, FLOAT, 40], None, 0),
    ('zero_length', module(SAT) + [12], None, 0),
    ('short_last', module(SAT) + [1 << 16 | 12], module(ext(30, NCLAMP, A, C0, C1)) + [1 << 16 | 12], 1),
]
# What the translator writes, through the exporter's pass, then through the loader's
SOURCE = (ext(30, FCLAMP, A, C0, C1) + ext(31, FMIN, A, B) + ext(32, FMAX, C, C5) + ext(33, FMIN, 32, 30), ext(30, NCLAMP, A, C0, C1) +
          ext(31, NMIN, A, B) + ext(32, NMAX, C, C5) + ext(33, NMIN, 32, 30))
RAW = module(SOURCE[0])
EXPORTED = list(struct.unpack(f'<{len(x) // 4}I', x)) if (x := spv_precise.lower(struct.pack(f'<{len(RAW)}I', *RAW))) else []
FN = op(54, VOID, MAIN, 0, FNTY)


def split(words):   # before the function (the exporter may declare types there), and from it on
    i = next(i for i in range(len(words)) if words[i:i + 5] == FN)
    return words[:i], words[i:]


V2, V4, B2, IMG, SIMG, PSIMG, TEX, UV, Z2, ONE2, U32, U0, SI = range(40, 53)


def tex_module(body):   # %UV: an undefined vec2; %SI: the texture loaded
    w = module([]); i = next(i for i in range(len(w)) if w[i:i + 5] == op(54, VOID, MAIN, 0, FNTY)); j = i + 5 + 2
    decl = (op(71, TEX, 34, 0) + op(71, TEX, 33, 0), op(23, V2, FLOAT, 2) + op(23, V4, FLOAT, 4) + op(23, B2, BOOL, 2) + op(25, IMG, FLOAT, 1, 0, 0, 0, 1, 0) +
            op(27, SIMG, IMG) + op(32, PSIMG, 0, SIMG) + op(21, U32, 32, 0) + op(43, U32, U0, 0) + op(44, V2, Z2, C0, C0) + op(44, V2, ONE2, C1, C0) + op(59, PSIMG, TEX, 0))
    d = next(n for n in range(5, i) if w[n:n + 2] == op(19, VOID)); e = next(n for n in range(5, i) if w[n:n + 6] == op(16, MAIN, 17, 1, 1, 1))
    w[e - 4] = 4   # a fragment shader: implicit levels of detail
    return w[:e] + op(16, MAIN, 7) + decl[0] + w[d:i] + decl[1] + w[i:j] + op(1, V2, UV) + op(61, SIMG, SI, TEX) + op(1, FLOAT, A) + body + op(253) + op(56)


def uv_guard(n, r, zero=Z2):
    return op(156, B2, n, UV) + op(169, V2, r, n, zero, UV)


def samples(a, b, c, d):
    return op(88, V4, 30, SI, a, 2, C0) + op(96, V4, 31, SI, b, U0) + op(88, V4, 32, SI, c, 2, C0) + op(87, V4, 33, SI, d)


TEX_IN = uv_guard(20, 21) + uv_guard(22, 23) + uv_guard(24, 25, ONE2)
TEX_CASES = [   # name, module, the rewritten module for DM_VK_TEX_NAN_GUARD=0, coordinates changed
    ('tex', tex_module(TEX_IN + samples(21, 23, 25, UV)), tex_module(uv_guard(24, 25, ONE2) + samples(UV, UV, 25, UV)), 2),
    ('tex_read_too', tex_module(uv_guard(20, 21) + op(87, V4, 30, SI, 21) + op(81, FLOAT, 31, 21, 0)),
     tex_module(uv_guard(20, 21) + op(87, V4, 30, SI, UV) + op(81, FLOAT, 31, 21, 0)), 1),
    ('tex_and_saturate', tex_module(uv_guard(26, 27) + op(87, V4, 34, SI, 27) + SAT), tex_module(op(87, V4, 34, SI, UV) + SAT), 1),
]
CASES.append(('exported', EXPORTED, split(EXPORTED)[0] + split(module(SOURCE[1]))[1], 6))


def num_min(a, b):
    return b if math.isnan(a) else a if math.isnan(b) else min(a, b)


def num_max(a, b):
    return b if math.isnan(a) else a if math.isnan(b) else max(a, b)


def evaluate(words, a, b, c):
    """What the module's min / max / clamp and multiplies give for %A, %B, %C (NMin / NMax / NClamp by their definition: the operand that is a number)"""
    v, i = {A: a, B: b, C: c}, 5
    out = {}
    while i < len(words):
        n, code = words[i] >> 16, words[i] & 0xffff
        x = words[i + 1:i + n]
        if code == 43: v[x[1]] = struct.unpack('<f', struct.pack('<I', x[2]))[0]
        elif code == 156: v[x[1]] = math.isnan(v[x[2]])
        elif code == 169: v[x[1]] = v[x[3]] if v[x[2]] else v[x[4]]
        elif code == 133: out[x[1]] = v[x[1]] = v[x[2]] * v[x[3]]
        elif code == 12:
            q = [v[y] for y in x[4:]]
            out[x[1]] = v[x[1]] = {NMIN: num_min, NMAX: num_max, NCLAMP: lambda p, lo, hi: num_min(num_max(p, lo), hi)}[x[3]](*q)
        i += n
    return {k: 'nan' if math.isnan(x) else x for k, x in out.items()}


class NanGuardsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
        if not cc:
            raise unittest.SkipTest('no C compiler')
        fn = csrc.function(csrc.read('nxnative/dm/android/gfx_vk_shader.c'), 'static uint32_t spv_nan_guards(', 'gfx_vk_shader.c')
        arrays = '\n'.join(f'static const uint32_t {name}[] = {{{", ".join(map(hex, src))}}};' for name, src, _, _ in CASES + TEX_CASES)
        runs = '\n'.join(f'    run("{name}", {name}, sizeof {name} / 4, {what});' for what in (1, 2, 3) for name, _, _, _ in CASES + TEX_CASES)
        with tempfile.TemporaryDirectory() as d:
            src, exe = Path(d) / 't.c', Path(d) / 't.exe'
            src.write_text(HARNESS.replace('@FN@', fn).replace('@ARRAYS@', arrays).replace('@RUNS@', runs), encoding='utf-8')
            flags = ['-std=c11', '-Wall', '-Werror']
            r = subprocess.run([cc, *flags, '-fsanitize=address,undefined', str(src), '-o', str(exe)], capture_output=True, text=True) if sys.platform != 'win32' else None
            if not r or r.returncode:   # no sanitizer runtime: a plain build
                r = subprocess.run([cc, *flags, str(src), '-o', str(exe)], capture_output=True, text=True)
            if r.returncode:
                raise AssertionError(r.stderr)
            r = subprocess.run([str(exe)], capture_output=True, text=True)
        if r.returncode:
            raise AssertionError(r.stdout + r.stderr)
        cls.out = {}
        for line in r.stdout.splitlines():
            name, sites, coords, *rest = line.split()
            cls.out[name] = int(sites), [int(x, 16) for x in rest], int(coords)

    def test_words(self):
        for name, src, want, sites in CASES:
            with self.subTest(name):
                for what in (1, 3):
                    self.assertEqual(self.out[f'{name}{what}'][0], sites, 'sites')
                    self.assertEqual([f'{x:08x}' for x in self.out[f'{name}{what}'][1]], [f'{x:08x}' for x in want or src])
                self.assertEqual(self.out[name + '2'][1], src, 'min / max / clamp guards stay when only coordinates are asked for')

    def test_texture_coordinates(self):
        for name, src, want, coords in TEX_CASES:
            with self.subTest(name):
                self.assertEqual(self.out[name + '2'][2], coords)
                self.assertEqual([f'{x:08x}' for x in self.out[name + '2'][1]], [f'{x:08x}' for x in want])
                self.assertEqual(self.out[name + '1'][2], 0, 'the coordinates keep their guard by default')
        self.assertEqual(self.out['tex1'][1], TEX_CASES[0][1])
        self.assertEqual(self.out['tex_and_saturate3'][::2], (1, 1))

    def test_coordinates_guarded_unless_set(self):
        self.assertIn('getenv("DM_VK_TEX_NAN_GUARD"); tex = !(e && *e && !atoi(e));', csrc.read('nxnative/dm/android/gfx_vk_shader.c'))
        row = csrc.between(csrc.read('nxnative/dm/settings.tsv'), 'DM_VK_TEX_NAN_GUARD\t', '\n', 'settings.tsv')
        self.assertTrue(row.startswith('DM_VK_TEX_NAN_GUARD\tbool\t1\t'))

    def test_same_values(self):
        some = (math.nan, 0.0, 0.5, 1.0, -3.0, 7.0, math.inf, -math.inf)
        for name, src, want, _ in CASES:
            if want is None or name == 'short_last': continue
            for a in some:
                for b in some:
                    for c in some:
                        self.assertEqual(evaluate(self.out[name + '1'][1], a, b, c), evaluate(src, a, b, c), (name, a, b, c))

    def test_only_adreno_drops_them(self):
        row = csrc.between(csrc.read('nxnative/dm/android/gfx_vk_quirks.c'), '{VQ_NAN_GUARD,', '},', 'gfx_vk_quirks.c')
        self.assertIn(', not_adreno,', row)
        self.assertIn('int what = !vk_quirk(VQ_NAN_GUARD) | !tex << 1;', csrc.read('nxnative/dm/android/gfx_vk_shader.c'))

    def test_fixtures_valid(self):
        val = shutil.which('spirv-val')
        if not val:
            self.skipTest('no spirv-val')
        with tempfile.TemporaryDirectory() as d:
            for name, src, _, _ in CASES + TEX_CASES:
                if name in ('truncated', 'zero_length', 'short_last', 'other_set'): continue
                for kind, words in (('in', src), ('out', self.out[name + '1'][1]), ('both', self.out[name + '3'][1])):
                    p = Path(d) / f'{name}_{kind}.spv'
                    p.write_bytes(struct.pack(f'<{len(words)}I', *words))
                    r = subprocess.run([val, '--target-env', 'vulkan1.1', str(p)], capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, f'{name} {kind}: {r.stdout}{r.stderr}')


if __name__ == '__main__':
    unittest.main()
