"""The NVN trampolines (nvn_thunks.S) write to nvn_slot only while nvn_counting is set, and hle_nvn.c sets it for every frame whose counts it logs or writes: the log and DM_NVN_TSV are
those of trampolines that always count."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc   # noqa: E402
import host_cc   # noqa: E402

GFX = Path(__file__).resolve().parents[1] / 'nxnative/dm/gfx'
SLOT, FLAG = 0x100000, 0x200000

HARNESS = r'''
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define NVN_NFUNC 6
#define LOG(...) do { printf(__VA_ARGS__); putchar('\n'); } while (0)
static const char *nvn_names[NVN_NFUNC] = {"nvnA", "nvnB", "nvnC", "nvnD", "nvnE", "nvnF"};
static uint64_t g_frame; static void cs_dump(void) {}
CUT
static int g_always, g_stores;
static void thunk(int i) { if (g_always || nvn_counting[0]) { atomic_fetch_add(&nvn_slot[i].cnt, 1); g_stores++; } }
int main(int argc, char **argv) {
    g_always = argc > 1 && atoi(argv[1]);
    for (int f = 0; f < 905; f++) { for (int i = 0; i < NVN_NFUNC; i++) for (int k = 0; k < (f * 7 + i * 3) % 5; k++) thunk(i); dump_frame(); }
    fprintf(stderr, "%d\n", g_stores); return 0;
}
'''


def run_thunk(body, counting, fail_first):
    """Interpret one trampoline → (registers, memory writes, the register branched to)"""
    r, writes, mem, lost = {f'x{i}': 1000 + i for i in range(31)}, [], {FLAG: counting, SLOT + 32: 41, SLOT + 40: 0xF00D}, fail_first
    r['sp'] = 0x300000
    labels = {m[1]: k for k, line in enumerate(body) if (m := re.match(r'(\d):', line))}
    sym = {'_nvn_slot': SLOT, '_nvn_counting': FLAG}
    def addr(t): m = re.fullmatch(r'(_\w+)@PAGE(?:OFF)?(?:\+(\d+))?', t); return sym[m[1]] + int(m[2] or 0)
    k = 0
    for _ in range(60):
        op, _, rest = re.sub(r'^\d:\s*', '', body[k].strip()).partition(' '); a = [x.strip() for x in re.split(r',\s*(?![^\[]*\])', rest)]; k += 1
        if op == 'adrp': r[a[0]] = addr(a[1]) & ~0xFFF
        elif op == 'add': r[a[0]] = r[a[1]] + (int(a[2][1:]) if a[2][0] == '#' else addr(a[2]) & 0xFFF)
        elif op in ('ldr', 'ldxr'):
            m = re.fullmatch(r'\[(\w+)(?:, (.+))?\]', a[1]); off = m[2] or '#0'
            at = r[m[1]] + (int(off[1:]) if off[0] == '#' else addr(off) & 0xFFF); r['x' + a[0][1:]] = mem[at]
            if len(a) > 2: r[m[1]] += int(a[2][1:])
        elif op == 'str': assert a[1] == '[sp, #-16]!'; r['sp'] -= 16; mem[r['sp']] = r[a[0]]
        elif op == 'stxr':
            st, lost = lost, 0; r['x' + a[0][1:]] = st
            if not st: mem[r[a[2][1:-1]]] = r[a[1]]; writes.append((r[a[2][1:-1]], r[a[1]]))
        elif op in ('cbnz', 'b'):
            if op == 'b' or r['x' + a[0][1:]]: k = labels[a[-1][0]]
        elif op == 'br': return r, writes, r[a[0]]
        else: raise AssertionError(body[k - 1])
    raise AssertionError('no end')


class NvnThunks(unittest.TestCase):
    def body(self, i):
        text = csrc.read('nxnative/dm/gfx/nvn/nvn_thunks.S'); return [x for x in text.split(f'\n_nvnth_{i}:\n')[1].split('    .globl')[0].split('\n') if x.strip()]

    def test_a_call_writes_nothing_shared_unless_counts_are_wanted(self):
        for counting, fail in ((0, 0), (1, 0), (1, 1)):
            r, writes, to = run_thunk(self.body(2), counting, fail)
            self.assertEqual(to, 0xF00D)
            self.assertEqual(writes, [(SLOT + 32, 42)] if counting else [])
            self.assertEqual(r['x16'], SLOT + 32)   # the unimplemented, timing and big-stack entries find the function by it
            self.assertEqual({k: v for k, v in r.items() if k not in ('x16', 'x17')}, {**{f'x{i}': 1000 + i for i in range(31) if i not in (16, 17)}, 'sp': 0x300000})

    def test_the_generated_files_are_current(self):
        with tempfile.TemporaryDirectory() as t:
            subprocess.run([sys.executable, str(GFX / 'tools/gen_protos.py'), str(GFX / 'nvn/include/nvn.h'), str(GFX / 'nvn/names.txt'), str(Path(t) / 'nvn_protos.h')], check=True, capture_output=True)
            for f in ('nvn_protos.h', 'nvn_thunks.S', 'nvn_count.h'): self.assertEqual((Path(t) / f).read_text(encoding='utf-8'), (GFX / 'nvn' / f).read_text(encoding='utf-8'), f)

    @unittest.skipUnless(host_cc.posix(), 'a POSIX host C compiler is required')
    def test_every_logged_count_is_complete(self):
        src = csrc.read('nxnative/dm/gfx/nvn/hle_nvn.c')
        cut = csrc.between(src, 'typedef struct { _Atomic uint64_t cnt; void *fn; } nvn_slot_t;', 'extern void *nvn_thunk[NVN_NFUNC];')
        cut += csrc.between(src, 'static uint64_t g_prev[NVN_NFUNC];', '    // Every 300 frames read resident memory') + '}\n'
        with tempfile.TemporaryDirectory(prefix='nx2a-nvn-thunks-') as tmp:
            c, exe, tsv = Path(tmp) / 't.c', Path(tmp) / 't', Path(tmp) / 'n.tsv'
            c.write_text(HARNESS.replace('CUT\n', cut, 1), encoding='utf-8')
            subprocess.run(['cc', '-std=gnu11', '-O1', '-w', str(c), '-o', str(exe)], check=True, timeout=60)
            base = {k: v for k, v in os.environ.items() if not k.startswith('DM_NVN_')}
            for extra, all_ in (({}, 0), ({'DM_NVN_FRAMES': '8'}, 0), ({'DM_NVN_FRAMES': '0'}, 0), ({'DM_NVN_TSV': str(tsv)}, 1), ({'DM_NVN_TSV': str(tsv), 'DM_NVN_TSV_CALLS': '0'}, 0)):
                got = []
                for always in '10':
                    p = subprocess.run([str(exe), always], env=base | extra, capture_output=True, text=True, check=True, timeout=60)
                    got.append((p.stdout, tsv.read_text() if 'DM_NVN_TSV' in extra else '', int(p.stderr)))
                self.assertEqual(got[0][:2], got[1][:2], extra)
                self.assertIn('frame 900:', got[0][0])
                if all_: self.assertEqual(got[0][2], got[1][2])
                else: self.assertLess(got[1][2], got[0][2] / 50)


if __name__ == '__main__':
    unittest.main()
