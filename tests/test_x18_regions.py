"""x18 in regions (dm/tools/x18_regions.py): the rewriter runs on synthetic modules, and the original and the rewritten code run in a small interpreter from the same state: same registers,
memory and guest x18 at the end, whichever instruction control came in at. No game files are needed."""
import os, random, re, struct, subprocess, sys, tempfile, unittest
from pathlib import Path

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

TOOLS = Path(__file__).resolve().parents[1] / 'nxnative/dm/tools'
sys.path.insert(0, str(TOOLS))
import x18_regions
from nso_asm import ADDI, ADDR, ADRP, B, LDP, LDRX, NOP, SLOT_OFF, STP, STRX, SUBI

RET, START, ID = 0xD65F03C0, 0x40, 'aa55' * 8
TP, BLOCK, SP, MEM = 0x7000000000, 0x7100000000, 0x7200000000, 0x7300000000
M64 = (1 << 64) - 1
md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
def MOVZ(d, v): return 0xD2800000 | v << 5 | d
def EOR(d, n, m): return 0xCA000000 | m << 16 | n << 5 | d
def CMP(n, m): return 0xEB00001F | m << 16 | n << 5
def CB(nz, t, words): return 0xB4000000 | nz << 24 | (words & 0x7FFFF) << 5 | t
def TB(nz, t, bit, words): return 0x36000000 | nz << 24 | bit << 19 | (words & 0x3FFF) << 5 | t
def BC(cond, words): return 0x54000000 | (words & 0x7FFFF) << 5 | cond
def BR_W(words): return 0x14000000 | words & 0x3FFFFFF


def nso(words):
    """One function at START as an uncompressed NSO, with the unwind table the rewriter takes functions from"""
    text = bytearray(START); struct.pack_into('<II', text, 0, NOP, 8); text += struct.pack(f'<{len(words)}I', *words)
    text += bytes(-len(text) % 0x1000); ro = len(text)
    text[8:12] = b'MOD0'; struct.pack_into('<i', text, 8 + 16, ro - 8)
    eh = struct.pack('<4BiIii', 1, 0x1B, 0x03, 0x3B, 0, 1, START - ro, 0); eh += bytes(0x1000 - len(eh)); data = bytes(0x1000)
    h = bytearray(0x100); h[:4] = b'NSO0'; h[0x40:0x50] = bytes.fromhex(ID); at = 0x100
    for i, (mo, s) in enumerate(((0, text), (ro, eh), (ro + 0x1000, data))):
        struct.pack_into('<III', h, 0x10 + 16 * i, at, mo, len(s)); struct.pack_into('<I', h, 0x60 + 4 * i, len(s)); at += len(s)
    return bytes(h + text + eh + data)


def rewrite(words, regions=True, cuts=()):
    """→ (the rewritten image, {fixups key: value}, [(copy, original, instructions)])"""
    with tempfile.TemporaryDirectory() as t:
        t = Path(t); (t / 'm.nso').write_bytes(nso(words)); env = dict(os.environ, DM_TARGET='android', DM_X18_REGIONS=str(int(regions)))
        env.pop('DM_PATCHES_EXTRA', None)
        if cuts: (t / 'patches.py').write_text(f'CUTS = {{{ID!r}: {list(cuts)!r}}}\n'); env['DM_PATCHES_EXTRA'] = str(t / 'patches.py')
        r = subprocess.run([sys.executable, str(TOOLS / 'patch_nso.py'), str(t / 'm.nso'), str(t), 'main'], env=env, capture_output=True, text=True)
        if r.returncode: raise AssertionError(r.stderr)
        fix = dict(l[2:].split('\t') for l in (t / 'main.fixups.tsv').read_text().splitlines())
        runs = [tuple(int(x, 0) for x in l.split('\t')) for l in (t / 'main.x18.tsv').read_text().splitlines()] if regions else []
        return (t / 'main.patched.bin').read_bytes(), fix, runs


class Cpu:
    """Runs code until ret. new: rewritten code, whose guest x18 is the slot; the machine's x18 may not change"""
    def __init__(self, code, new, regs, x18, below=()):
        self.code, self.r = code, {f'x{i}': regs[i] for i in range(31)}; self.r['sp'] = SP; self.r['x18'] = 0x5c5c if new else x18
        self.mem = {TP + 16: BLOCK, BLOCK + 8: x18}; self.new, self.steps, self.f = new, 0, (0, 0)
    def g(self, n): return 0 if n in ('xzr', 'wzr') else self.r['x' + n[1:]] & 0xFFFFFFFF if n[0] == 'w' else self.r[{'fp': 'x29', 'lr': 'x30'}.get(n, n)]
    def s(self, n, v):
        if n not in ('xzr', 'wzr'): self.r[{'fp': 'x29', 'lr': 'x30'}.get(n, 'x' + n[1:] if n[0] == 'w' else n)] = v & (0xFFFFFFFF if n[0] == 'w' else M64)
    def ld(self, a): return self.mem.get(a, a * 0x9E3779B97F4A7C15 & M64)   # untouched memory: any value, the same in both runs
    def run(self, pc, limit=20000):
        v = lambda o: int(o[1:], 0) if o[0] == '#' else self.g(o)
        cache = {}
        while self.steps < limit:
            if pc not in cache: cache[pc] = next(md.disasm(self.code[pc:pc + 4], pc))
            i = cache[pc]; m, o = i.mnemonic, [x.strip() for x in re.split(r',\s*(?![^\[]*\])', i.op_str)]; pc += 4; self.steps += 1
            if m in ('ldr', 'ldur', 'str', 'stur', 'ldp', 'stp'):
                a = re.fullmatch(r'\[(\w+)(?:, (#-?\w+))?\]', o[-1]); a = self.g(a[1]) + (int(a[2][1:], 0) if a[2] else 0) & M64
                for k, t in enumerate(o[:-1]):
                    if m[0] == 'l': o[k] = self.ld(a + 8 * k & M64)
                    else: self.mem[a + 8 * k & M64] = self.g(t)
                if m[0] == 'l':
                    for t, x in zip(i.op_str.split(', '), o[:-1]): self.s(t, x)
            elif m == 'mrs': self.s(o[0], TP); assert o[1] == 'tpidr_el0'
            elif m in ('mov', 'adrp', 'adr'): self.s(o[0], v(o[1]))
            elif m == 'add': self.s(o[0], self.g(o[1]) + v(o[2]))
            elif m == 'sub': self.s(o[0], self.g(o[1]) - v(o[2]))
            elif m == 'eor': self.s(o[0], self.g(o[1]) ^ self.g(o[2]))
            elif m == 'cmp': self.f = (self.g(o[0]), v(o[1]))
            elif m == 'nop': pass
            elif m == 'ret': break
            elif m == 'b': pc = v(o[0])
            elif m in ('cbz', 'cbnz'): pc = v(o[1]) if (self.g(o[0]) == 0) == (m == 'cbz') else pc
            elif m in ('tbz', 'tbnz'): pc = v(o[2]) if (self.g(o[0]) >> v(o[1]) & 1 == 0) == (m == 'tbz') else pc
            elif m in ('b.eq', 'b.ne', 'b.lo', 'b.hs'): a, b = self.f; pc = v(o[0]) if {'b.eq': a == b, 'b.ne': a != b, 'b.lo': a < b, 'b.hs': a >= b}[m] else pc
            else: raise AssertionError(f'{m} {i.op_str}')
        else: return None
        if self.new:
            assert self.r['x18'] == 0x5c5c, "the machine's x18 was written"
            self.r['x18'] = self.mem[BLOCK + 8]
        return self.r, {a: x for a, x in self.mem.items() if not (a >> 32 == BLOCK >> 32 or SP - 32 <= a < SP)}, self.f


def loop(n=1000):
    """x18 carried round a loop, with a branch inside it"""
    return [MOVZ(18, 0), MOVZ(1, n),
            LDRX(2, 0), ADDR(18, 18, 2), TB(0, 18, 0, 2), EOR(18, 18, 1), STRX(18, 0, 1), SUBI(1, 1, 1), CB(1, 1, -6),
            ADDR(0, 18, 1), RET]


def program(rnd, wide):
    """Random straight code, forward branches and counted loops; wide: every register is in use, so no region can span all of it"""
    regs = [r for r in range(29) if r not in (0, 18)] if wide else [1, 2, 3, 9, 10]
    out = []
    def reg(): return 18 if rnd.random() < .35 else rnd.choice(regs)
    for _ in range(rnd.randrange(2, 6)):
        lo, body = len(out), []
        for _ in range(rnd.randrange(3, 40)):
            d, n, m = reg(), reg(), reg(); k = rnd.randrange(12)
            body.append([ADDR(d, n, m), EOR(d, n, m), ADDI(d, n, 5), SUBI(d, n, 9), LDRX(d, 0, rnd.randrange(8)), STRX(d, 0, rnd.randrange(8)), LDP(d, n if n != d else (d + 1) % 17, 0, 16), STP(d, n, 0, 32),
                         MOVZ(d, rnd.randrange(999)), CMP(n, m), NOP, ('adrp', d)][k])
        for i in range(len(body)):   # branches forward, also to the end of the block
            if rnd.random() < .15:
                t = rnd.randrange(i + 1, len(body) + 1) - i
                body[i] = rnd.choice([CB(0, reg(), t), CB(1, reg(), t), TB(0, reg(), 3, t), TB(1, reg(), 0, t), BC(rnd.choice((0, 1, 2, 3)), t), BR_W(t)])
        out += body
        if rnd.random() < .5: out += [LDRX(29, 0, 63), SUBI(29, 29, 1), STRX(29, 0, 63), CB(1, 29, -len(body) - 3)]   # the counter is in memory, x29 its scratch
    at = [ADRP(w[1], START + 4 * i, 0x5000) if isinstance(w, tuple) else w for i, w in enumerate(out)]
    return at + [RET]


class X18Regions(unittest.TestCase):
    def same(self, words, image, pc, rnd, limit=20000):
        regs = [rnd.choice((MEM, rnd.getrandbits(64), rnd.randrange(16))) for _ in range(31)]; regs[0] = MEM; x18 = rnd.choice((MEM, rnd.getrandbits(64), 3))
        orig = bytes(START) + struct.pack(f'<{len(words)}I', *words); a, b = Cpu(orig, False, regs, x18), Cpu(image, True, regs, x18)
        for c in (a, b): c.mem[MEM + 63 * 8] = 3   # the loops' counter
        ra = a.run(pc, limit)
        if ra is None: return None
        self.assertEqual(b.run(pc, 40 * limit), ra, f'from {pc:#x}')
        return a.steps, b.steps

    def test_a_loop_runs_its_own_instructions(self):
        words = loop(); a, b = self.same(words, rewrite(words)[0], START, random.Random(1)); single = self.same(words, rewrite(words, regions=False)[0], START, random.Random(1))[1]
        self.assertLess(b, a * 1.02)
        self.assertGreater(single, a * 3)

    def test_random_programs_from_every_place(self):
        rnd = random.Random(7); ran = 0
        for k in range(24):
            words = program(rnd, wide=k % 2 == 1); image, _, _ = rewrite(words)
            for pc in range(START, START + 4 * len(words), 4): ran += self.same(words, image, pc, rnd, 3000) is not None
        self.assertGreater(ran, 500)

    def test_a_cut_the_loader_may_undo_is_not_copied(self):
        words = loop(); at = START + 4 * 6   # str x18 → keep that site; the cut is the load two before it
        cut = START + 4 * 2
        runs = rewrite(words)[2]; self.assertTrue(any(o <= cut < o + 4 * n for _, o, n in runs))
        image, _, runs = rewrite(words, cuts=[(cut, struct.pack('<I', words[2]).hex(), struct.pack('<I', LDRX(2, 0, 3)).hex(), 'test')])
        self.assertFalse(any(o <= cut < o + 4 * n for _, o, n in runs))
        self.assertTrue(any(o <= at < o + 4 * n for _, o, n in runs))
        self.assertEqual(image[cut:cut + 4], struct.pack('<I', LDRX(2, 0, 3)))
        words[2] = LDRX(2, 0, 3); self.assertIsNotNone(self.same(words, image, START, random.Random(3)))

    def test_what_ends_a_copy(self):
        def kind(w): i = next(md.disasm(struct.pack('<I', w), 0)); return x18_regions.kind(w, i.op_str)
        for w in (0x94000010, RET, 0xD63F0100, 0xD4000001, 0xD53BD040, 0xC85F7C01, 0xC8027C01, 0xD503305F, 0x58000040, SUBI(31, 31, 16), 0xA9BF7BFD, 0xF84107E0, 0xF81F03E1, 0xD503203F):
            self.assertIsNone(kind(w), hex(w))
        for w in (NOP, 0xD5033BBF, 0xC8DFFC01, 0xC89FFC01, 0xF94003E0, 0x1E214000, 0x3DC00020): self.assertEqual(kind(w), 'ok', hex(w))

    def test_the_slot_is_read_unless_x18_is_overwritten(self):
        w18 = 18
        for w in (MOVZ(w18, 1), ADDR(w18, 1, 2), LDRX(w18, 1), 0xAA0103F2, 0x1B027C32): self.assertTrue(x18_regions.fresh18(w), hex(w))
        for w in (0xF2800032, ADDR(w18, 18, 2), ADDR(w18, 2, 18), LDRX(w18, 18), 0xB3400032, 0x1B024832, 0xF9800032, 0x9A920032, STRX(w18, 1), ADDR(1, 18, 2)): self.assertFalse(x18_regions.fresh18(w), hex(w))
        for w in (STRX(w18, 1), ADDR(1, 18, 18), CB(1, 18, 4), LDRX(1, 18), 0x3DC00032): self.assertFalse(x18_regions.writes18(w), hex(w))
        for w in (0xF2800032, LDRX(w18, 1), LDP(1, 18, 0, 0), 0xF8408641, 0x9E660012): self.assertTrue(x18_regions.writes18(w), hex(w))

    def test_the_host_keeps_the_slots_where_the_code_reads_them(self):
        _, fix, _ = rewrite(loop()); src = (TOOLS.parent / 'host/loader.c').read_text(encoding='utf-8')
        m = re.search(r'g_key18 = (\d+); g_keytls = (\d+); g_keytlr = (\d+); g_keygate = (\d+);', src)
        self.assertEqual([8 * int(x) for x in m.groups()], [SLOT_OFF[k] for k in ('K18', 'KTLS', 'KTLR', 'KGATE')])
        self.assertEqual(int(fix['SLOTS'], 0), SLOT_OFF['K18'])


if __name__ == '__main__':
    unittest.main()
