"""The NVN functions that skip the big stack's entry (hle_nvn.c g_leaf) run on the game's own stack, which can be a few KB: each must compile to code that calls nothing, so a log,
a lock or an environment read added to one later fails here. And DM_NVN_LEAF=0 puts every one of them back behind the entry."""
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

DM = csrc.REPO / 'nxnative/dm'
SRC = 'nxnative/dm/gfx/nvn/hle_nvn.c'
ALLOWED = {'memset', 'memcpy', 'dm_bigstack_call'}   # the first two of a small fixed size (a call only on some compilers); the last is the way to a log: it switches the stack itself (nvnVertexAttribStateSetFormat)

# What a function could reach is declared here, so that a call of it compiles and is then reported by name
PRE = r'''
#include <stdint.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <pthread.h>
#include "nvn_obj.h"
#include "nvn_protos.h"
#define NVN(name, ret, ...) ret __attribute__((noinline)) h_##name(__VA_ARGS__)
#define NVN_NOPROTO NVN
void called_log(const char *, ...);
#define LOG called_log
#define OLOG called_log
#define ONCE_LOG called_log
uint64_t dm_bigstack_call(uint64_t (*fn)(void *), void *arg);
'''


def leaves(src): return re.findall(r'"(nvn\w+)"', csrc.between(src, 'static const char *const g_leaf[] = {', '\n};', SRC))


def definition(src, name):
    m = re.search(rf'^NVN(?:_NOPROTO)?\({name},.*$', src, re.M)
    if not m: raise csrc.CutError(f'{name} is in g_leaf and has no NVN() definition in {SRC}')
    line = m[0].split('   //')[0].rstrip()
    return line if line.endswith('}') else src[m.start():src.index('\n}\n', m.start()) + 3]


def calls(asm):
    """{function: symbols it calls or jumps to} from the compiler's assembly (x86-64 or arm64, ELF or Mach-O)"""
    out, cur = {}, None
    for line in asm.split('\n'):
        if m := re.match(r'_?([A-Za-z]\w*)(?:\.cold\S*)?:', line):   # (gcc puts a function's unlikely part under <name>.cold)
            if not re.match(r'L[\dA-Z]', m[1]): cur = out.setdefault(m[1], set())
            continue
        m = re.match(r'\s+(callq?|jmpq?|bl|b|blr|br)\s+(\S+)', line)
        if m and cur is not None and not re.match(r'\.?L', m[2]) and '.cold' not in m[2]: cur.add(re.sub(r'@.*', '', m[2]).lstrip('_') if m[2].startswith('_') else re.sub(r'@.*', '', m[2]))
    return out


# The real slot table, registration and lookup, over fake implementations of every function but the empty ones
SLOTS = r'''
#define _GNU_SOURCE
#include <stdarg.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define NVN_NFUNC NFUNC
#define LOG(...) (fprintf(stderr, __VA_ARGS__), fputc('\n', stderr))
static void die(const char *f, ...) { va_list a; va_start(a, f); vfprintf(stderr, f, a); abort(); }
const char *nvn_names[NVN_NFUNC] = {NAMES}; void *nvn_thunk[NVN_NFUNC]; static char impl[NVN_NFUNC];
typedef struct { _Atomic uint64_t cnt; void *fn; } nvn_slot_t; nvn_slot_t nvn_slot[NVN_NFUNC];
void nvn_unimpl_entry(void) {} void nvn_prof_entry(void) {} void nvn_big_entry(void) {} void *nvn_big_real[NVN_NFUNC], *nvn_real[NVN_NFUNC]; static int g_nvn_prof; static unsigned g_nsem;
static int empty(const char *n);
static void nvn_init_slots(void) { static int done; if (done) return; done = 1; for (int i = 0; i < NVN_NFUNC; i++) nvn_slot[i].fn = empty(nvn_names[i]) ? (void *)nvn_unimpl_entry : (void *)&impl[i]; }
CUT
static int empty(const char *n) { for (unsigned k = 0; k < sizeof g_nops / sizeof *g_nops; k++) if (!strcmp(n, g_nops[k])) return 1; return 0; }
int main(int argc, char **argv) {
    if (argc > 1) setenv("DM_NVN_LEAF", argv[1], 1);   // as on Android: env.txt is read after the constructors
    nvn_lookup("nvnBufferGetAddress");
    for (int i = 0; i < NVN_NFUNC; i++) {   // name, entry (leaf: straight to the implementation)
        void *f = nvn_slot[i].fn; int big = f == (void *)nvn_big_entry, prof = f == (void *)nvn_prof_entry; if (prof) { f = nvn_real[i]; big = f == (void *)nvn_big_entry; } if (big) f = nvn_big_real[i];
        printf("%s %s%s %d\n", nvn_names[i], prof ? "prof-" : "", big ? "big" : "direct", f == (void *)&impl[i]); }
    return 0;
}
'''


class NvnLeaf(unittest.TestCase):
    def setUp(self): self.src = csrc.read(SRC)

    @unittest.skipUnless(host_cc.posix(), 'a POSIX host C compiler is required')
    def test_each_listed_function_calls_nothing(self):
        names = leaves(self.src); self.assertGreater(len(names), 80); self.assertEqual(len(names), len(set(names)))
        macros = [x for x in self.src.split('\n') if re.match(r'#define (B|SB|TB|TX|CTX|VW|CVW|ST|BB|BF|QB)\(', x)]
        bufs = [x for x in self.src.split('\n') if re.match(r'typedef struct \{.*\} (buf_builder_t|buf_t);', x)]
        helpers = [next(x for x in self.src.split('\n') if x.startswith(h)) for h in ('static void ev_signal(', 'static uint64_t va_off_red(')]
        with tempfile.TemporaryDirectory(prefix='nx2a-nvn-leaf-') as t:
            c, s = Path(t) / 't.c', Path(t) / 't.s'; c.write_text(PRE + '\n'.join(macros + bufs + helpers + [definition(self.src, n) for n in names]) + '\n', encoding='utf-8')
            p = subprocess.run(['cc', '-std=gnu11', '-O2', '-w', '-Werror=implicit-function-declaration', '-fno-strict-aliasing', '-fno-stack-protector', '-fno-asynchronous-unwind-tables', '-fcf-protection=none' if os.uname().machine == 'x86_64' else '-O2',
                                f'-I{DM / "gfx/nvn"}', f'-I{DM / "gfx/tex"}', f'-I{DM / "gfx/nvn/include"}', '-S', str(c), '-o', str(s)], capture_output=True, text=True, timeout=60)
            self.assertEqual(p.returncode, 0, p.stderr[-3000:]); got = calls(s.read_text(encoding='utf-8'))
        for n in names:
            self.assertIn('h_' + n, got); self.assertLessEqual(got['h_' + n], ALLOWED, f'{n} is in g_leaf and calls out: take it off the list, or move the call to dm_bigstack_call')

    @unittest.skipUnless(host_cc.posix(), 'a POSIX host C compiler is required')
    def test_the_switch_puts_them_back_on_the_big_stack(self):
        names = [x for x in csrc.read('nxnative/dm/gfx/nvn/names.txt').split() if x]; leaf = set(leaves(self.src))
        cut = (csrc.function(self.src, 'static void nvn_prof_install(void) {', SRC) + 'static void nvn_leaf_install(void);\n' + csrc.function(self.src, 'static void *nvn_lookup(const char *name) {', SRC)
               + csrc.between(self.src, 'static void nvn_nop(void) {}', '// ---------- Window / present ----------', SRC))
        nops = set(re.findall(r'"(nvn\w+)"', csrc.between(self.src, 'static const char *const g_nops[] = {', '\n};', SRC)))
        with tempfile.TemporaryDirectory(prefix='nx2a-nvn-leaf-') as t:
            c, exe = Path(t) / 't.c', Path(t) / 't'
            c.write_text(SLOTS.replace('NFUNC NFUNC', f'NFUNC {len(names)}').replace('{NAMES}', '{' + ','.join(f'"{n}"' for n in names) + '}').replace('CUT\n', cut, 1), encoding='utf-8')
            subprocess.run(['cc', '-std=gnu11', '-O1', '-w', str(c), '-o', str(exe)], check=True, timeout=60)
            base = {k: v for k, v in os.environ.items() if not k.startswith('DM_')}
            for arg, env, off in (([], {}, 0), (['0'], {}, 1), ([], {'DM_NVN_LEAF': '0'}, 1), (['1'], {}, 0), (['0'], {'DM_NVN_PROF': '1'}, 1), ([], {'DM_NVN_PROF': '1', 'DM_NVN_LEAF': '0'}, 1), ([], {'DM_NVN_PROF': '1'}, 0)):
                out = subprocess.run([str(exe), *arg], env=base | env, capture_output=True, text=True, check=True, timeout=60)
                self.assertEqual('go through the big stack again' in out.stderr, bool(off))
                for n, how, real in (x.split() for x in out.stdout.splitlines()):
                    if n in nops: continue
                    direct = n.startswith('nvnCommandBuffer') or (n in leaf and not off)
                    self.assertEqual(how.replace('prof-', ''), 'direct' if direct else 'big', (n, arg, env))
                    if real != '1': self.assertEqual((arg, env, n in leaf), (['0'], {'DM_NVN_PROF': '1'}, True), n)   # big entry over the timing wrapper


if __name__ == '__main__':
    unittest.main()
