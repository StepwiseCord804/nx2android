"""host/lse.h: the game's load-exclusive / store-exclusive loops as LSE instructions, in place (DM_LSE).

Loops of every kind, width, order and register choice go through lse_patch (compiled for this PC), and a small interpreter over capstone's decoding runs the words before and after:
1) registers, flags, memory and the way out are the same, also after a pass whose store failed because another core wrote; the acquire and release are the loop's own
2) the shapes compilers make are replaced, and what must stay stays: other loops, a lock's poll, a byte compared with a whole register, a loop another branch enters in the middle
No game files are needed.
"""
from pathlib import Path
import random
import re
import struct
import subprocess
import sys
import tempfile
import unittest

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_cc   # noqa: E402

HOST = Path(__file__).resolve().parent.parent / 'nxnative/dm/host'
HARNESS = r'''
#include <stdio.h>
#include "lse.h"
int main(int c, char **v) {   // <level> <words in the first range> < code > code; the counts on stderr
    static uint32_t w[1 << 21]; size_t n = fread(w, 4, 1 << 21, stdin), a = (size_t)atol(v[2]); lse_count k; (void)c;
    lse_code r[2] = {{w, a}, {w + a, n - a}}; lse_patch(r, 2, atoi(v[1]), &k);
    fwrite(w, 4, n, stdout); fprintf(stderr, "%u %u %u %u %u %u", k.add, k.bits, k.swap, k.cas, k.inside, k.all); return 0;
}
'''
md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
NOP, SLOT = 0xD503201F, 8   # words a loop gets in the test's code

ldx = lambda sz, a, b, t: sz << 30 | 0x085F7C00 | a << 15 | b << 5 | t
stx = lambda sz, l, b, s, t: sz << 30 | 0x08007C00 | s << 16 | l << 15 | b << 5 | t
cb = lambda nz, sf, r, off: sf << 31 | 0x34000000 | nz << 24 | (off & 0x7FFFF) << 5 | r
bcond = lambda c, off: 0x54000000 | (off & 0x7FFFF) << 5 | c
OPS = {   # name: (sf, d, n, m, imm) → word
    'add': lambda sf, d, n, m, i: sf << 31 | 0x0B000000 | m << 16 | n << 5 | d, 'sub': lambda sf, d, n, m, i: sf << 31 | 0x4B000000 | m << 16 | n << 5 | d,
    'and': lambda sf, d, n, m, i: sf << 31 | 0x0A000000 | m << 16 | n << 5 | d, 'bic': lambda sf, d, n, m, i: sf << 31 | 0x0A200000 | m << 16 | n << 5 | d,
    'orr': lambda sf, d, n, m, i: sf << 31 | 0x2A000000 | m << 16 | n << 5 | d, 'eor': lambda sf, d, n, m, i: sf << 31 | 0x4A000000 | m << 16 | n << 5 | d,
    'orn': lambda sf, d, n, m, i: sf << 31 | 0x2A200000 | m << 16 | n << 5 | d, 'adds': lambda sf, d, n, m, i: sf << 31 | 0x2B000000 | m << 16 | n << 5 | d,
    'addi': lambda sf, d, n, m, i: sf << 31 | 0x11000000 | (i & 0xFFF) << 10 | n << 5 | d, 'subi': lambda sf, d, n, m, i: sf << 31 | 0x51000000 | (i & 0xFFF) << 10 | n << 5 | d,
    'subsi': lambda sf, d, n, m, i: sf << 31 | 0x71000000 | (i & 0xFFF) << 10 | n << 5 | d, 'subs': lambda sf, d, n, m, i: sf << 31 | 0x6B000000 | m << 16 | n << 5 | d,
    'ands': lambda sf, d, n, m, i: sf << 31 | 0x6A000000 | m << 16 | n << 5 | d, 'bics': lambda sf, d, n, m, i: sf << 31 | 0x6A200000 | m << 16 | n << 5 | d,
    'addi12': lambda sf, d, n, m, i: sf << 31 | 0x11400000 | (i & 0xFFF) << 10 | n << 5 | d,
    'andi': lambda sf, d, n, m, i: sf << 31 | 0x12000000 | bits(sf, i) << 10 | n << 5 | d, 'orri': lambda sf, d, n, m, i: sf << 31 | 0x32000000 | bits(sf, i) << 10 | n << 5 | d,
    'andsi': lambda sf, d, n, m, i: sf << 31 | 0x72000000 | bits(sf, i) << 10 | n << 5 | d,
    'eori': lambda sf, d, n, m, i: sf << 31 | 0x52000000 | bits(sf, i) << 10 | n << 5 | d}
CMPS = {'cmp': lambda sf, n, m, i: sf << 31 | 0x6B00001F | m << 16 | n << 5, 'cmpi': lambda sf, n, m, i: sf << 31 | 0x7100001F | (i & 0xFFF) << 10 | n << 5,
        'uxtb': lambda sf, n, m, i: sf << 31 | 0x6B20001F | m << 16 | n << 5, 'uxth': lambda sf, n, m, i: sf << 31 | 0x6B20201F | m << 16 | n << 5}


def bits(sf, i):
    """a logical immediate's 13 bits (N:immr:imms) from any number: every element size, run and rotation comes up"""
    es = [2, 4, 8, 16, 32] + [64] * sf; e = es[i % len(es)]; i //= len(es); k = 1 + i % (e - 1); r = i // 64 % e
    return (e == 64) << 12 | r << 6 | (~(2 * e - 1) & 63 if e < 64 else 0) | (k - 1)


def run(words, regs, mem, nzcv, others=()):
    """→ (registers, memory word, flags, exit in words from the start). others: values another core writes just before a store-exclusive, which then fails"""
    reg, mon, pc = list(regs), False, 0
    def get(n):
        if n in ('wzr', 'xzr'): return 0
        v = sp if n == 'sp' else reg[int(n[1:])]
        return v & 0xFFFFFFFF if n[0] == 'w' else v
    def put(n, v):
        if n not in ('wzr', 'xzr'): reg[int(n[1:])] = v & (0xFFFFFFFF if n[0] == 'w' else (1 << 64) - 1)
    sp = 1 << 40
    target = lambda s: (int(s[1:], 0) ^ 1 << 63) - (1 << 63) >> 2   # (capstone prints a negative address as 64 bits)
    for _ in range(100):
        if not 0 <= pc < len(words): return reg, mem, nzcv, pc
        i = next(md.disasm(struct.pack('<I', words[pc]), 4 * pc)); m = i.mnemonic; pc += 1
        if m == 'nop': continue
        ops = [{'fp': 'x29', 'lr': 'x30'}.get(o, o) for o in re.split(r', ', i.op_str.replace('[', '').replace(']', ''))]
        width = {'b': 8, 'h': 16}.get(m[-1] if re.match(r'(ld|st|cas|swp)', m) else '', 32 if ops[0][0] == 'w' else 64)
        imm = lambda s: int(s.lstrip('#'), 0)
        val = lambda: imm(ops[-1]) & (1 << (32 if ops[0][0] == 'w' else 64)) - 1 if ops[-1][0] == '#' else get(ops[-1])
        if re.fullmatch(r'lda?xr[bh]?', m): put(ops[0], mem & (1 << width) - 1); mon = True
        elif re.fullmatch(r'stl?xr[bh]?', m):
            assert ops[0][1:] not in (ops[1][1:], ops[2][1:]) or ops[0] == 'wzr', 'unpredictable'
            width = {'b': 8, 'h': 16}.get(m[-1], 32 if ops[1][0] == 'w' else 64); assert mon; mon = False
            if others: mem = others.pop(0); put(ops[0], 1)
            else: mem = mem & ~((1 << width) - 1) | get(ops[1]) & (1 << width) - 1; put(ops[0], 0)
        elif re.fullmatch(r'(swp|cas|ld(add|clr|eor|set))a?l?[bh]?', m):
            assert ops[2] == 'sp' or get(ops[2]) == regs[int(ops[2][1:])], 'the address changed'
            mask = (1 << width) - 1; old = mem & mask; a = get(ops[0]) & mask; b = get(ops[1]) & mask
            if m[:3] == 'cas': new = b if old == a else old; put(ops[0], old)
            else: new = {'swp': a, 'ldadd': old + a, 'ldclr': old & ~a, 'ldeor': old ^ a, 'ldset': old | a}[m[:3] if m[:3] == 'swp' else m[:5]]; put(ops[1], old)
            mem = mem & ~mask | new & mask
        elif m == 'mov' or m == 'movn': put(ops[0], val())
        elif m == 'mvn': put(ops[0], ~get(ops[1]))
        elif m == 'neg': put(ops[0], -get(ops[1]))
        elif m.rstrip('s') in ('add', 'sub', 'and', 'orr', 'eor', 'bic', 'orn') and len(ops) == 3:
            x, y = get(ops[1]), val(); w = 32 if ops[0][0] == 'w' else 64; top = lambda v: v >> w - 1 & 1
            v = {'add': x + y, 'sub': x - y, 'and': x & y, 'orr': x | y, 'eor': x ^ y, 'bic': x & ~y, 'orn': x | ~y}[m.rstrip('s')]; c = v & (1 << w) - 1; put(ops[0], v)
            if m[-1] == 's': nzcv = (top(c), c == 0, v >> w & 1 if m == 'adds' else x >= y if m == 'subs' else 0, top((x ^ c) & (y ^ c)) if m == 'adds' else top((x ^ y) & (x ^ c)) if m == 'subs' else 0)
        elif m == 'cmp':
            w = 32 if ops[0][0] == 'w' else 64; x = get(ops[0])
            y = get(ops[1]) & (0xFF if ops[2] == 'uxtb' else 0xFFFF) if len(ops) == 3 else val()
            r = (x - y) & (1 << w) - 1; nzcv = (r >> w - 1, r == 0, x >= y, ((x ^ y) & (x ^ r)) >> w - 1 & 1)
        elif m == 'b.ne': pc = pc if nzcv[1] else target(ops[0])
        elif m in ('cbnz', 'cbz'): pc = target(ops[1]) if (get(ops[0]) != 0) == (m == 'cbnz') else pc
        else: raise AssertionError(f'{m} {i.op_str}')
    raise AssertionError('no way out')


@unittest.skipUnless(host_cc.posix(), 'needs a C compiler')
class Lse(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory(); c = Path(cls.dir.name) / 't.c'; cls.exe = Path(cls.dir.name) / 't'
        c.write_text(HARNESS, encoding='utf-8')
        san = ['-fsanitize=undefined', '-fno-sanitize-recover=all'] if host_cc.ubsan() else []
        r = subprocess.run(['cc', '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', *san, f'-I{HOST}', str(c), '-o', str(cls.exe)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr

    @classmethod
    def tearDownClass(cls): cls.dir.cleanup()

    def patch(self, words, level=2, split=None):
        r = subprocess.run([str(self.exe), str(level), str(len(words) if split is None else split)], input=struct.pack(f'<{len(words)}I', *words), capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        return list(struct.unpack(f'<{len(words)}I', r.stdout)), [int(x) for x in r.stderr.split()]

    def loops(self, rnd, n):
        """n random loops, each (words, the retry goes to its head)"""
        for _ in range(n):
            odd = rnd.random() < .06; pool = rnd.sample([r for r in range(31) if r != 18], 5)
            if rnd.random() < .4: pool[rnd.randrange(5)] = pool[rnd.randrange(5)]   # registers that coincide
            if rnd.random() < .1: pool[rnd.randrange(5)] = 31
            if rnd.random() < .05: pool[rnd.randrange(5)] = 18
            b, old, new, st, m = pool; sz = rnd.randrange(4); sf = (sz == 3) ^ (rnd.random() < .15); i = rnd.getrandbits(30)
            if rnd.random() < .3: i = rnd.choice((0, 1, 0xFF, 0x100, 0xFFF)) if rnd.random() < .5 else i & 3
            L, S = ldx(sz, rnd.getrandbits(1), b, old), stx(sz, rnd.getrandbits(1), b, st, new)
            if odd: S ^= rnd.choice((1 << 30, 1 << 5))   # another width or address than the load's
            kind = rnd.choice(('swap', 'op', 'op', 'op', 'zero', 'cmp', 'cmp')); head = rnd.random() < .8
            if kind == 'swap': w = [L, S]
            elif kind == 'op':
                n, o = (m, old) if rnd.random() < .15 else (old, m); w = [L, OPS[rnd.choice(list(OPS))](sf, new, n, o, i), S]
            elif kind == 'zero': w = [L, cb(1, sf, old, rnd.choice((3, 7, 40, 3, -30, -1, 1))), S]
            else: w = [L, CMPS[rnd.choice(('cmp', 'cmp', 'cmpi', 'uxtb', 'uxth'))](sf, old, m, i), bcond(1, rnd.choice((3, 7, 40, 3, -30, -2, 1))), S]
            w.append(0x7100001F | st << 5 if kind == 'cmp' and rnd.random() < .2 else cb(rnd.random() < .97, 0, st, -len(w) if head else 60))
            yield w, head

    def test_same_result(self):
        rnd = random.Random(5); made = list(self.loops(rnd, 16000)); code = []
        for w, _ in made: code += w + [NOP] * (SLOT - len(w))
        out, counts = self.patch(code); done = {}
        self.assertEqual(counts[5], len(made)); self.assertTrue(all(c > 200 for c in counts[:4]), counts)
        for j, (w, head) in enumerate(made):
            new = out[SLOT * j:SLOT * j + len(w)]; self.assertEqual(out[SLOT * j + len(w):SLOT * j + SLOT], [NOP] * (SLOT - len(w)))
            if new == w: continue
            text = '; '.join(f'{i.mnemonic} {i.op_str}' for q in (w, new) for i in md.disasm(struct.pack(f'<{len(q)}I', *q), 0))
            names = [next(md.disasm(struct.pack('<I', x), 0)).mnemonic for x in w + new]
            atom, = [x for x in names[len(w):] if re.match('ld|cas|swp', x)]; core = re.sub('^(cas|swp|ld...)', '', atom); done[atom] = done.get(atom, 0) + 1
            self.assertEqual(('a' in core, 'l' in core), ('ldax' in ' '.join(names[:len(w)]), 'stlx' in ' '.join(names[:len(w)])), text)
            self.assertIsNone(re.search(r'\b[wx]18\b', text), text)   # the guest's x18 is a slot: such words are not code
            k = 8 << (w[0] >> 30)
            for t in range(4):
                regs = [rnd.choice((rnd.getrandbits(64), rnd.getrandbits(3), rnd.getrandbits(32), rnd.getrandbits(8))) for _ in range(31)]; mem = rnd.choice((rnd.getrandbits(64), rnd.getrandbits(3), 0))
                rm = w[1] >> 16 & 31; flags = tuple(bool(rnd.getrandbits(1)) for _ in range(4))
                if t & 1 and rm != 31: mem = regs[rm] & (1 << k) - 1 | mem >> k << k   # a compare that finds what it expects
                if t & 1 and w[1] >> 24 & 0x7F == 0x71: mem = (w[1] >> 10 & 0xFFF) & (1 << k) - 1 | mem >> k << k
                self.assertEqual(run(w, regs, mem, flags), run(new, regs, mem, flags), text)
                if head and w[-1] >> 24 == 0x35 and not (names[1] == 'cmp' and w[1] >> 24 & 0x7F == 0x6B and rm == w[-1] & 31):   # another core's write in between: the loop's next pass
                    st, later, left = w[-1] & 31, rnd.choice((mem, rnd.getrandbits(64), 0)), []; left.append(later); a, z = run(w, regs, mem, flags, left), run(new, regs, later, flags)
                    if left: continue   # it left before the store
                    if a[0][st] != z[0][st]: a[0][st] = z[0][st] = 0   # (the failed store's 1 stays when the next compare leaves: a scratch register no code reads there)
                    if names[1] == 'cmp' or names[1] == 'cbnz': self.assertEqual((a[0], a[1], a[3]), (z[0], z[1], z[3]), text)
                    else: self.assertEqual(a, z, text)
        for a in ('ldadd', 'ldclr', 'ldeor', 'ldset', 'swp', 'cas'):
            for o in ('', 'a', 'l', 'al'):
                for s in ('', 'b', 'h'): self.assertIn(a + o + s, done)

    def test_what_compilers_make(self):
        """clang 18 -O2 -mcpu=cortex-a57 for std::atomic, one of each shape; and level 1 leaves the compare-exchanges"""
        w8, w9, w10 = 8, 9, 10
        yes = {'fetch_add(1)': [ldx(2, 1, 0, w8), OPS['addi'](0, w9, w8, 0, 1), stx(2, 1, 0, w10, w9), cb(1, 0, w10, -3)],
               'add_fetch(1)': [ldx(2, 1, 0, w8), OPS['addi'](0, w8, w8, 0, 1), stx(2, 1, 0, w9, w8), cb(1, 0, w9, -3)],
               'fetch_sub(1) == 1': [ldx(2, 1, 0, w8), OPS['subsi'](0, w8, w8, 0, 1), stx(2, 1, 0, w9, w8), cb(1, 0, w9, -3)],
               'fetch_sub(v)': [ldx(3, 1, 0, w8), OPS['sub'](1, w9, w8, 1, 0), stx(3, 1, 0, w10, w9), cb(1, 0, w10, -3)],
               'fetch_and(~4), byte': [ldx(0, 0, 8, 0), 0x927DF809, stx(0, 0, 8, w10, w9), cb(1, 0, w10, -3)],
               'exchange(0)': [ldx(2, 1, 8, 0), stx(2, 0, 8, w9, 31), cb(1, 0, w9, -2)]}
        cas = {'compare_exchange_strong(0, v)': [ldx(2, 1, 0, w8), cb(1, 0, w8, 4), stx(2, 0, 0, w8, 1), cb(1, 0, w8, -3)],
               'compare_exchange_strong(1, 2), halfword': [ldx(1, 0, 0, w9), CMPS['cmpi'](0, w9, 0, 1), bcond(1, 4), stx(1, 1, 0, w9, w8), cb(1, 0, w9, -4)],
               'compare_exchange_weak(e, v), e gone after it': [ldx(3, 1, 0, w8), CMPS['cmp'](1, w8, w9, 0), bcond(1, 6), stx(3, 0, 0, w9, 2), 0x7100001F | 9 << 5],
               'compare_exchange_weak(e, v)': [ldx(3, 0, 0, w8), CMPS['cmp'](1, w8, w9, 0), bcond(1, 6), stx(3, 1, 0, w9 + 1, 1), 0x7100001F | 10 << 5]}
        for name, w in {**yes, **cas}.items():
            with self.subTest(name):
                for level in (0, 1, 2): self.assertEqual(self.patch(w, level)[0] != w, level >= (2 if name in cas else 1), level)

    def test_what_stays(self):
        inc = [ldx(2, 1, 0, 8), OPS['addi'](0, 9, 8, 0, 1), stx(2, 1, 0, 10, 9), cb(1, 0, 10, -3)]
        for name, w in {'a lock poll': [ldx(2, 1, 0, 9), cb(1, 0, 9, -1), stx(2, 0, 0, 9, 8), cb(1, 0, 9, -3)],
                        'a lock poll with clrex before the loop': [ldx(2, 1, 0, 9), cb(1, 0, 9, -2), stx(2, 0, 0, 9, 8), cb(1, 0, 9, -3)],
                        'a lock poll that compares': [ldx(2, 1, 0, 9), CMPS['cmp'](0, 9, 7, 0), bcond(1, -2), stx(2, 0, 0, 10, 8), cb(1, 0, 10, -4)],
                        'the same with clrex before the loop': [0xD5033F5F, ldx(2, 1, 0, 9), CMPS['cmp'](0, 9, 7, 0), bcond(1, -3), stx(2, 0, 0, 10, 8), cb(1, 0, 10, -4)],
                        'a byte against a whole register': [ldx(0, 1, 0, 8), CMPS['cmp'](0, 8, 9, 0), bcond(1, 5), stx(0, 1, 0, 10, 2), cb(1, 0, 10, -4)],
                        'a byte against 0x100': [ldx(0, 1, 0, 8), CMPS['cmpi'](0, 8, 0, 0x100), bcond(1, 5), stx(0, 1, 0, 10, 2), cb(1, 0, 10, -4)],
                        'another address': [inc[0], inc[1], stx(2, 1, 1, 10, 9), inc[3]], 'another width': [inc[0], inc[1], stx(3, 1, 0, 10, 9), inc[3]],
                        'cut off by the end': inc[:3], 'a pair': [0x887F2009 | 0, *inc[1:]],
                        'two operations': [inc[0], inc[1], OPS['andi'](0, 9, 9, 0, 7), inc[2], cb(1, 0, 10, -4)]}.items():
            with self.subTest(name): self.assertEqual(self.patch(w)[0], w)
        push = [NOP] * 4 + [OPS['orr'](1, 7, 31, 9, 0), ldx(3, 1, 0, 9), CMPS['cmp'](1, 9, 7, 0), bcond(1, -3), stx(3, 0, 0, 10, 8), cb(1, 0, 10, -4)]
        self.assertNotEqual(self.patch(push)[0], push)   # the same shape with the value just read as the next one expected: a list's push
        # a branch from anywhere in the module (here the patch area) into the middle: left alone; to its head or just behind it: replaced
        for at in range(0, 5):
            for name, enc in {'b': lambda d: 0x14000000 | d & 0x3FFFFFF, 'bl': lambda d: 0x94000000 | d & 0x3FFFFFF, 'b.eq': lambda d: bcond(0, d), 'cbz': lambda d: cb(0, 1, 3, d),
                              'tbnz': lambda d: 0x37000000 | (d & 0x3FFF) << 5 | 3, 'tbz x': lambda d: 0xB6000000 | (d & 0x3FFF) << 5 | 3}.items():
                for back in (False, True):   # the branch before or after the loop
                    code = [NOP] * 300; p, q = (20, 200) if back else (200, 20); code[p:p + 4] = inc; code[q] = enc(p + at - q)
                    out, k = self.patch(code, split=100)
                    with self.subTest(branch=name, at=at, back=back): self.assertEqual((out[p:p + 4] == inc, k[4]), (0 < at < 4, int(0 < at < 4)))

    def test_the_loader_patches_before_it_seals(self):
        s = (HOST / 'loader.c').read_text(encoding='utf-8')
        body = s[s.rindex('static void map_image(module_t *m, const char *dir) {'):s.index('void load_modules(')]
        self.assertEqual(len(re.findall(r'revert_cuts\(m, dir\); install_key_page\(m\);\s+lse_module\(m, [^;]+\); seal_text\(m\);', body)), 2)
        lvl = s[s.index('static int lse_level(void) {'):s.index('static void lse_module(')]
        for need in ('getenv("DM_LSE")', 'AT_HWCAP', 'exynos9810'): self.assertIn(need, lvl)


if __name__ == '__main__':
    unittest.main()
