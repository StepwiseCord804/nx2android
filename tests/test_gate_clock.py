"""The gate from game code into the host (nxnative/dm/host/entry.S _dm_gate) and the guest clock behind it (hle_os.c). A counter read is answered in the gate's first instructions
with the value guest_ns gives, and leaves every other register, the flags and the floating point state alone; every other gate still gets the full frame, a paused thread's context.
The assembled entry.S runs in a small interpreter, hle_os.c and hle.c on the build machine with a made-up counter. No game files are needed."""
from pathlib import Path
import functools
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

REPO = Path(__file__).resolve().parent.parent
DM = REPO / 'nxnative/dm'
M64 = (1 << 64) - 1
CODE, CLK, TAB, SP, C_FN = 0x10000000, 0x20000000, 0x30000000, 0x7000000000, 0x11000000
RET, HASH, BITS = 0x5500001234 & ~3, 0x9E3779B97F4A7C15, 15
SVC, CNTPCT, CNTVCT, OBS, SPIN = range(5)
WHOLE, FRAC, DIV = 52, ((10**9 % 19200000) << 64) // 19200000, 0x346DC5D63886594B   # a 19.2 MHz counter
md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)


@functools.lru_cache(maxsize=None)
def gate_code():
    """entry.S as the Android build assembles it → ({address: instruction}, _dm_gate's address), its symbols bound to CLK, TAB and C_FN"""
    cc = next((c for c in ('clang', 'cc') if shutil.which(c)), None)
    if not cc: return None
    with tempfile.TemporaryDirectory() as t:
        s, o = Path(t) / 'e.S', Path(t) / 'e.o'
        subprocess.run([sys.executable, str(DM / 'android/tools/darwin2elf.py'), str(DM / 'host/entry.S'), str(s)], check=True)
        asm = lambda f: subprocess.run([cc, '--target=aarch64-linux-android31', '-c', str(f), '-o', str(o)], capture_output=True, text=True)
        (Path(t) / 'probe.S').write_text('    mrs x0, cntvct_el0\n')
        if asm(Path(t) / 'probe.S').returncode: return None   # this compiler has no arm64 target
        r = asm(s)
        if r.returncode: raise AssertionError(r.stderr[-3000:])
        e = o.read_bytes()
    shoff, = struct.unpack_from('<Q', e, 0x28); n, = struct.unpack_from('<H', e, 0x3C)
    sec = [struct.unpack_from('<IIQQQQIIQQ', e, shoff + 64 * i) for i in range(n)]
    symtab = next(x for x in sec if x[1] == 2); strs = sec[symtab[6]]; syms = []
    for i in range(symtab[5] // 24):
        nm, _, _, shn, val, _ = struct.unpack_from('<IBBHQQ', e, symtab[4] + 24 * i); a = strs[4] + nm; syms.append((e[a:e.index(b'\0', a)].decode(), shn, val))
    ti = next(i for i, x in enumerate(sec) if x[1] == 1 and x[2] & 4 and x[5]); text = bytearray(e[sec[ti][4]:sec[ti][4] + sec[ti][5]])
    ext = {'dm_gclk': CLK, 'dm_gate_tab': TAB, 'gate_dispatch': C_FN}
    for x in sec:
        if x[1] != 4 or x[7] != ti: continue
        for i in range(x[5] // 24):
            off, info, add = struct.unpack_from('<QQq', e, x[4] + 24 * i); name, shn, val = syms[info >> 32]; w, = struct.unpack_from('<I', text, off); ty = info & 0xFFFFFFFF
            v = (CODE + val if shn == ti else ext.get(name, C_FN + 0x100)) + add; p = CODE + off
            if ty == 275: d = (v >> 12) - (p >> 12); w |= (d & 3) << 29 | (d >> 2 & 0x7FFFF) << 5
            elif ty in (277, 286): w |= (v & 0xFFF) >> (3 if ty == 286 else 0) << 10
            elif ty in (282, 283): w |= (v - p) >> 2 & 0x3FFFFFF
            else: raise AssertionError(f'relocation type {ty}')
            struct.pack_into('<I', text, off, w)
    start = CODE + next(v for nm, s, v in syms if nm == 'dm_gate'); end = CODE + next(v for nm, s, v in syms if nm == 'dm_thread_enter')
    return {a: next(md.disasm(bytes(text[a - CODE:a - CODE + 4]), a)) for a in range(start, end, 4)}, start


class Gate:
    """One pass through the gate. gates: {return point: (kind, N)}; count: the counter's reads; relag: the lag at its second read"""
    def __init__(self, gates, count=0, lag=0, ss=0, relag=None, vec=None, dispatch=None):
        self.r = {f'x{i}': 0x1111111111111111 * (i % 15 + 1) + i & M64 for i in range(31)}; self.r.update(x30=RET, sp=SP)
        self.q = [(0x0F1E2D3C4B5A6978 * (i + 3) & M64) << 64 | i * 0x0101010101010101 for i in range(32)]
        self.sys = {'nzcv': 0x60000000, 'fpsr': 0x08000011, 'fpcr': 0x01C00000}; self.mem, self.log, self.writes, self.calls = {}, [], [], 0
        self.count, self.relag, self.dispatch = count, relag, dispatch
        whole, frac, div = vec or (WHOLE, FRAC, DIV)
        for i, v in enumerate((lag, HASH, whole, frac, div, ss)): self.put(CLK + 8 * i, v, 8)
        for ret, (kind, n) in gates.items():
            i = ((ret >> 2) * HASH & M64) >> (64 - BITS)
            while self.get(TAB + 24 * i, 8): i = (i + 1) & ((1 << BITS) - 1)
            self.put(TAB + 24 * i, ret, 8); self.put(TAB + 24 * i + 8, kind, 4); self.put(TAB + 24 * i + 12, n, 4)
        self.writes = []; self.first = (dict(self.r), list(self.q), dict(self.sys))
    def get(self, a, n): return int.from_bytes(bytes(self.mem.get(a + i, 0) for i in range(n)), 'little')
    def put(self, a, v, n):
        self.writes.append((a, n))
        for i in range(n): self.mem[a + i] = v >> 8 * i & 255
    def g(self, n):
        n = {'fp': 'x29', 'lr': 'x30'}.get(n, n)
        if n in ('xzr', 'wzr'): return 0
        return self.q[int(n[1:])] if n[0] == 'q' else self.r['x' + n[1:]] & 0xFFFFFFFF if n[0] == 'w' else self.r[n]
    def s(self, n, v):
        n = {'fp': 'x29', 'lr': 'x30'}.get(n, n)
        if n[0] == 'q': self.q[int(n[1:])] = v
        elif n[0] == 'w': self.r['x' + n[1:]] = v & 0xFFFFFFFF
        elif n != 'xzr': self.r[n] = v & M64
    def run(self):
        code, pc = gate_code(); v = lambda o: int(o[1:], 0) if o[0] == '#' else self.g(o); size = lambda n: {'q': 16, 'w': 4}.get(n[0], 8); taken = False
        for self.steps in range(1, 1000):
            i = code[pc]; m, o = i.mnemonic, [x.strip() for x in re.split(r',\s*(?![^\[]*\])', i.op_str)]; pc += 4; self.log.append(m)
            if m in ('ldr', 'ldur', 'str', 'stur', 'ldp', 'stp'):
                k = 2 if m[2] == 'p' else 1; regs, at, post = o[:k], o[k], o[k + 1:]
                f = [x.strip() for x in at.strip('[]!').split(',')]; b = self.g(f[0]); a = b
                if len(f) > 1: a += v(f[1]) << (int(f[2].split('#')[1], 0) if len(f) > 2 else 0)
                a &= M64
                if at[-1] == '!': self.s(f[0], a)
                if post: self.s(f[0], b + v(post[0]))
                for j, n in enumerate(regs):
                    if m[0] == 's': self.put(a + j * size(n), self.g(n), size(n))
                vals = [self.get(a + j * size(n), size(n)) for j, n in enumerate(regs)]
                if m[0] == 'l':
                    for n, x in zip(regs, vals): self.s(n, x)
            elif m == 'mrs':
                if o[1] in self.sys: self.s(o[0], self.sys[o[1]])
                else:
                    self.log[-1] = o[1].lower(); assert 'cntvct' in o[1].lower() or 's3_3_c14_c0_6' in o[1].lower(), i.op_str
                    self.s(o[0], self.count)
                    if self.relag is not None: self.put(CLK, self.relag, 8); self.writes.pop()
            elif m == 'msr': self.sys[o[0]] = self.g(o[1]); self.log[-1] = 'msr ' + o[0]
            elif m in ('mov', 'adrp', 'adr'): self.s(o[0], v(o[1]))
            elif m in ('add', 'sub'):
                x = v(o[2]) << (int(o[3].split('#')[1], 0) if len(o) > 3 else 0); self.s(o[0], self.g(o[1]) + (x if m == 'add' else -x))
            elif m == 'eor': self.s(o[0], self.g(o[1]) ^ self.g(o[2]))
            elif m == 'lsr': self.s(o[0], self.g(o[1]) >> v(o[2]))
            elif m == 'lsl': self.s(o[0], self.g(o[1]) << v(o[2]))
            elif m == 'mul': self.s(o[0], self.g(o[1]) * self.g(o[2]))
            elif m == 'umulh': self.s(o[0], self.g(o[1]) * self.g(o[2]) >> 64)
            elif m == 'madd': self.s(o[0], self.g(o[1]) * self.g(o[2]) + self.g(o[3]))
            elif m == 'cmp': taken = self.g(o[0]) == v(o[1]); self.sys['nzcv'] = 0x60000000 if taken else 0x20000000
            elif m == 'b.eq': pc = v(o[0]) if taken else pc
            elif m in ('cbz', 'cbnz'): pc = v(o[1]) if (self.g(o[0]) == 0) == (m == 'cbz') else pc
            elif m in ('tbz', 'tbnz'): pc = v(o[2]) if (self.g(o[0]) >> v(o[1]) & 1 == 0) == (m == 'tbz') else pc
            elif m == 'b': pc = v(o[0])
            elif m == 'br': pc = self.g(o[0])
            elif m in ('isb', 'nop'): pass
            elif m == 'bl':
                assert v(o[0]) == C_FN; self.calls += 1; self.dispatch(self)
            elif m == 'ret': assert self.r['x30'] == self.first[0]['x30']; return self
            else: raise AssertionError(f'{m} {i.op_str}')
        raise AssertionError('no return')


def ns(count, whole=WHOLE, frac=FRAC): return count * whole + (count * frac >> 64)


@unittest.skipUnless(gate_code(), 'needs a compiler that assembles for arm64')
class GateAssembly(unittest.TestCase):
    def same(self, g, but=()):
        r, q, s = g.first
        self.assertEqual({k: v for k, v in g.r.items() if k not in but}, {k: v for k, v in r.items() if k not in but}); self.assertEqual(g.q, q); self.assertEqual(g.sys, s)

    def test_a_counter_read_is_answered_without_a_call(self):
        lag, count = 123456789, 987654321987
        for n in range(29):
            if n == 18: continue
            for kind in (CNTPCT, CNTVCT):
                for ss in (0, 1):
                    with self.subTest(n=n, kind=kind, ss=ss):
                        g = Gate({RET: (kind, n)}, count, lag, ss).run()
                        self.assertEqual((g.r[f'x{n}'], g.calls), (ns(count - lag) * 12 // 625, 0)); self.same(g, {f'x{n}'})
                        self.assertFalse([w for w in g.writes if not SP - 48 <= w[0] <= SP - w[1]])
                        self.assertFalse([m for m in g.log if m.startswith(('msr', 'cmp')) or m == 'nzcv'])   # no flag, no floating point state
                        self.assertLess(g.steps, 60)
                        at = next(i for i, m in enumerate(g.log) if m.startswith(('cntvct', 's3_3')))
                        self.assertEqual((g.log[at - 1] == 'isb', g.log[at] == 'cntvct_el0'), (not ss, not ss))   # one of the two ordered reads

    def dispatch(self, seen):
        def f(g):   # gate_dispatch(return point, frame) as C may leave the machine: every caller-saved register, the flags and the floating point state changed
            seen.append((g.r['x0'], g.r['x1'] - g.r['sp'], g.r['sp'] - SP, [g.get(g.r['x1'] + 8 * i, 8) for i in range(100)]))
            g.put(g.r['x1'] + 8, 0xC0DE, 8)   # an out-parameter in x1
            for i in (*range(18), 30): g.r[f'x{i}'] = 0xBAD0 + i
            for i in range(32): g.q[i] = 0xBAD if not 8 <= i < 16 else 0xBAD << 64 | g.q[i] & M64
            g.sys.update(nzcv=0x90000000, fpsr=0x10); g.sys.update(self.host)
        return f

    def full(self, gates, **kw):
        seen = []; g = Gate(gates, dispatch=self.dispatch(seen), **kw).run()
        self.assertEqual(len(seen), 1); ret, arg, sp, frame = seen[0]; r, q, s = g.first
        self.assertEqual((ret, arg, sp), (RET, 0, -800))
        self.assertEqual(frame[:31], [r[f'x{i}'] for i in range(31)])                      # hle_thread.c ctx_fill reads the frame of a paused thread
        self.assertEqual([frame[32 + 2 * i] | frame[33 + 2 * i] << 64 for i in range(32)], q); self.assertEqual(frame[96:99], [s['nzcv'], s['fpsr'], s['fpcr']])
        self.assertEqual(g.r['x1'], 0xC0DE); self.same(g, {'x1'}); return g

    host = {}
    def test_everything_else_gets_the_full_frame(self):
        clk = {RET: (CNTPCT, 0)}
        cases = {'svc': dict(gates={RET: (SVC, 1)}), 'svc 2': dict(gates={RET: (SVC, 2)}), 'obs': dict(gates={RET: (OBS, 1)}), 'spin': dict(gates={RET: (SPIN, 1)}), 'unknown': dict(gates={}),
                 'clock off': dict(gates=clk, lag=1 << 63 | 5), 'stopped meanwhile': dict(gates=clk, lag=5, relag=1 << 63 | 5, count=99), 'set going again meanwhile': dict(gates=clk, lag=5, relag=77, count=99)}
        cases.update({f'x{n}': dict(gates={RET: (CNTVCT, n)}) for n in (18, 29, 30, 31)})
        for name, kw in cases.items():
            with self.subTest(name): self.full(**kw)

    def test_fpcr_is_written_only_when_the_host_changed_it(self):
        self.assertNotIn('msr fpcr', self.full({RET: (SVC, 1)}).log)
        self.host = {'fpcr': 0}
        self.assertIn('msr fpcr', self.full({RET: (SVC, 1)}).log)

    def test_gates_that_share_a_slot(self):
        slot = lambda a: ((a >> 2) * HASH & M64) >> (64 - BITS)
        same = [a for a in range(RET + 4, RET + (1 << 21), 4) if slot(a) == slot(RET)][:3]; self.assertEqual(len(same), 3)
        g = Gate({**{a: (SVC, 9) for a in same}, RET: (CNTPCT, 7)}, 5000).run(); self.assertEqual((g.r['x7'], g.calls), (ns(5000) * 12 // 625, 0)); self.same(g, {'x7'})

    def test_the_table_s_end(self):   # the entry wrapped round to the start: found by gate_dispatch, not by reading on past the table
        global RET
        old, last = RET, (1 << BITS) - 1; at = [a for a in range(0x5500000000, 0x5500000000 + (1 << 21), 4) if (a >> 2) * HASH % (1 << 64) >> (64 - BITS) == last][:2]
        try: RET = at[1]; self.full({at[0]: (SVC, 1), at[1]: (CNTPCT, 0)})
        finally: RET = old


@unittest.skipUnless(sys.platform == 'linux', "the Android port's headers: Linux only")
class GuestClock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cc = shutil.which('cc') or shutil.which('clang')
        if not cc: raise unittest.SkipTest('a C compiler is required')
        cls.tmp = tempfile.TemporaryDirectory(); cls.addClassCleanup(cls.tmp.cleanup); t = Path(cls.tmp.name)
        (t / 'game_profile.h').write_text('#define DM_GAME_ENV ""\n#define DM_GAME_ALLOC_BIG_ALIGN 0\n', encoding='utf-8'); cls.exe = t / 'clock'
        r = subprocess.run([cc, '-O1', '-g', '-w', '-D_GNU_SOURCE', '-DDM_ANDROID=1', f'-DHLE_OS_C="{DM / "host/hle_os.c"}"', f'-DHLE_C="{DM / "host/hle.c"}"', f'-I{t}',
                            f'-I{DM / "android/compat/include"}', f'-I{DM / "host"}', '-o', str(cls.exe), str(REPO / 'tests/guest_clock_harness.c'), '-lpthread', '-ldl'], capture_output=True, text=True)
        if r.returncode: raise AssertionError(r.stderr[-6000:])

    def run_it(self, *args, **env):
        e = {k: v for k, v in os.environ.items() if not k.startswith('DM_')}
        r = subprocess.run([str(self.exe), *map(str, args)], capture_output=True, text=True, timeout=120, env={**e, **env}); self.assertEqual(r.returncode, 0, r.stderr[-3000:]); return r.stdout

    def test_freezes_and_where_a_gate_puts_the_value(self):
        for hz in (19200000, 24000000, 26000000, 62500000, 1000000000): self.run_it('check', hz)

    def test_no_read_goes_back(self): self.run_it('race')

    def test_tick_nap_still_sees_every_read(self):   # DM_TICK_NAP (hle.c): a thread that waits by the clock sleeps between its reads, through a gate or the import; without it none sleeps
        r = subprocess.run([str(self.exe), 'nap'], capture_output=True, text=True, timeout=60, env={**os.environ, 'DM_TICK_NAP': '500'})
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        for n in r.stdout.split(): self.assertGreater(int(n), 10, r.stdout)

    def test_a_counter_at_another_rate_is_not_used(self):
        self.assertEqual(self.run_it('rate', 19200000), 'counter\n')
        self.assertEqual(self.run_it('rate', 1000000000, 24000000), 'clock_gettime\n')
        self.assertEqual(self.run_it('rate', 19200000, 19392000), 'clock_gettime\n')
        self.assertEqual(self.run_it('rate', 19200000, DM_FAST_CLOCK='0'), 'clock_gettime\n')
        self.assertEqual(self.run_it('rate', 19200000, DM_DETCLOCK='16666667'), 'clock_gettime\n')

    def test_a_take_over_that_is_on_unless_its_switch_is_0(self):   # loader.c force_lookup: "NAME" needs the switch set, "!NAME" is off only at 0
        t = Path(self.tmp.name); src = (DM / 'host/loader.c').read_text(encoding='utf-8'); i = src.index('static void *force_lookup('); f = src[i:src.index('\n}\n', i) + 3]
        (t / 'f.c').write_text('#include <stdlib.h>\n#include <string.h>\n#include <stdio.h>\n#define LOG(...)\nstruct { int imports; } g_flag; void *hlecount_wrap(const char *a, const char *b, void *f) { return f; }\n'
                               'static int x; static struct { const char *name; void *fn; const char *why, *gate; } g_force[] = {{"a", &x, "", "DM_T"}, {"b", &x, "", "!DM_T"}, {"c", &x, "", NULL}}; static unsigned g_nforce = 3, g_force_hits[3];\n'
                               + f + 'int main(void) { printf("%d%d%d", !!force_lookup("a"), !!force_lookup("b"), !!force_lookup("c")); return !!force_lookup("d"); }\n', encoding='utf-8')
        subprocess.run(['cc', '-w', '-o', str(t / 'f'), str(t / 'f.c')], check=True)
        got = [subprocess.run([str(t / 'f')], env={} if v is None else {'DM_T': v}, capture_output=True, text=True, check=True).stdout for v in (None, '', '0', '1')]
        self.assertEqual(got, ['011', '011', '001', '111'])

    @unittest.skipUnless(gate_code(), 'needs a compiler that assembles for arm64')
    def test_the_gate_and_guest_ns_agree_to_the_tick(self):
        for hz in (19200000, 24000000, 1000000000):
            rows = [list(map(int, l.split())) for l in self.run_it('vec', hz).splitlines()]; lag, h, whole, frac, div, bits = rows[0]
            self.assertEqual((h, div, bits, whole, frac), (HASH, DIV, BITS, 10**9 // hz, (10**9 % hz << 64) // hz)); self.assertGreater(len(rows), 200)
            for count, ticks in rows[1:]:
                g = Gate({RET: (CNTPCT, 0)}, count, lag, vec=(whole, frac, div)).run(); self.assertEqual((g.r['x0'], g.calls), (ticks, 0), (hz, count))


if __name__ == '__main__':
    unittest.main()
