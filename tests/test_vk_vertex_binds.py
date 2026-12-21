"""The vertex buffers of a draw (nxnative/dm/android/gfx_vk_exec_draws.inc: prepare_draw's last step and bind_vbufs): the real code compiled on the host with
stand-ins for the memory pools and vkCmdBindVertexBuffers. Random draws over several command buffers: after each draw the driver must hold, for every binding,
the buffer and offset the draw's streams resolve to, and what earlier draws of the command buffer bound elsewhere must stay. Changed neighbouring bindings go
in one call; with DM_VK_VB_MERGE=0 each has its own, and both ways end with the same bindings."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc  # noqa: E402

HEADERS = csrc.REPO / 'nxnative/dm/third_party/vulkan-headers/include'
SRC = 'nxnative/dm/android/gfx_vk_exec_draws.inc'

HARNESS = r'''
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define VKRED_ONCE(...) ((void)0)
enum { VQ_VB_REBIND }; static int g_rebind; static int vk_quirk(int q) { (void)q; return g_rebind; }
typedef struct { uint64_t lo, hi, end; } vkpool_t;
static struct { struct { uint64_t address, size; } vbuf[16]; } S;
static uint64_t g_cmd_gen = 1; static int g_x_nobc, g_x_nobcm, g_bc_stale, g_var_now, g_vb_merge = 1, g_dbg;
static int dbg_draw(void) { return g_dbg; }
static struct { uint64_t gen; VkBuffer vb[17]; VkDeviceSize vo[17]; VkIndexType it; } g_bc;
enum { BCM_VB = 8 };
static const void *nvn_sparse_address_pool(uint64_t a, uint64_t n) { (void)a; (void)n; return NULL; }
static vkpool_t *vk_pool_of(uint64_t a, uint64_t n) { static vkpool_t p; (void)n; p.lo = a & ~0xffffull; p.hi = p.end = p.lo + 0x10000; return &p; }
static int vk_buf_at(uint64_t a, uint64_t n, VkBuffer *b, VkDeviceSize *o) { (void)n; if (!a) return 0; *b = (VkBuffer)(uintptr_t)(a >> 16); *o = a & 0xffff; return 1; }
static VkBuffer vk_zero_buffer(void) { return (VkBuffer)(uintptr_t)0xE0; }
static VkBuffer vk_default_attribute_buffer(void) { return (VkBuffer)(uintptr_t)0xDA; }
static void vk_cross(int k, uint64_t a, uint64_t n, const vkpool_t *p) { (void)k; (void)a; (void)n; (void)p; }
static VkBuffer d_vb[17]; static VkDeviceSize d_vo[17]; static uint64_t calls, bound; static int bad;   // what the driver holds
static void vkCmdBindVertexBuffers(VkCommandBuffer cb, uint32_t f, uint32_t n, const VkBuffer *b, const VkDeviceSize *o) {
    (void)cb; calls++; bound += n; if (!n || f + n > 17) { bad++; return; }
    for (uint32_t i = 0; i < n; i++) { if (!b[i]) bad++; d_vb[f + i] = b[i]; d_vo[f + i] = o[i]; }
}
@CUT@
static struct { uint32_t nbind; struct { uint32_t binding; } bind[17]; } k;
static void draw_vbufs(VkCommandBuffer cb) {
    VkBuffer xvb[16] = {0}; VkDeviceSize xvo[16] = {0};
@STEP@
}
static uint32_t rnd(void) { static uint32_t x = 2463534242u; x ^= x << 13; x ^= x >> 17; x ^= x << 5; return x; }
static uint64_t run(int merge) {   // the calls made
    g_vb_merge = merge; calls = 0; g_cmd_gen++; memset(d_vb, 0, sizeof d_vb); memset(d_vo, 0, sizeof d_vo);
    VkBuffer e_vb[17] = {0}; VkDeviceSize e_vo[17] = {0};
    for (int d = 0; d < 20000; d++) {
        if (rnd() % 100 == 0) { g_cmd_gen++; memset(d_vb, 0, sizeof d_vb); memset(d_vo, 0, sizeof d_vo); memset(e_vb, 0, sizeof e_vb); memset(e_vo, 0, sizeof e_vo); }   // a new command buffer
        g_rebind = d > 15000; g_x_nobc = d > 12000 && d < 13000;
        for (int s = 0; s < 16; s++) if (rnd() % 4 == 0) { S.vbuf[s].address = rnd() % 9 ? (uint64_t)(1 + rnd() % 5) << 16 | (rnd() % 8) * 16 : 0; S.vbuf[s].size = 64; }
        uint32_t used = rnd() & rnd() & 0xffff; k.nbind = 0;
        for (uint32_t s = 0; s < 16; s++) if (used >> s & 1) k.bind[k.nbind++].binding = s;
        if (rnd() % 5 == 0) k.bind[k.nbind++].binding = 16;
        draw_vbufs(0);
        for (uint32_t i = 0; i < k.nbind; i++) { uint32_t b = k.bind[i].binding; VkBuffer x = vk_default_attribute_buffer(); VkDeviceSize o = 0;
            if (b < 16 && !vk_buf_at(S.vbuf[b].address, 1, &x, &o)) { x = vk_zero_buffer(); o = 0; }
            e_vb[b] = x; e_vo[b] = o; }
        if (memcmp(e_vb, d_vb, sizeof e_vb) || memcmp(e_vo, d_vo, sizeof e_vo)) { fprintf(stderr, "draw %d: the driver's bindings are not the draw's\n", d); bad++; return 0; }
    }
    return calls;
}
int main(void) {
    // three neighbouring streams moved, then only the outer two, then nothing
    for (uint32_t s = 0; s < 3; s++) { k.bind[s].binding = s; S.vbuf[s].address = (s + 1) << 16; S.vbuf[s].size = 64; }
    k.nbind = 3; draw_vbufs(0); if (calls != 1 || bound != 3) { fprintf(stderr, "3 neighbours: %llu calls\n", (unsigned long long)calls); return 1; }
    S.vbuf[0].address += 16; S.vbuf[2].address += 16; draw_vbufs(0); if (calls != 3 || bound != 5) { fprintf(stderr, "outer two of 3: %llu calls\n", (unsigned long long)calls); return 1; }
    draw_vbufs(0); if (calls != 3) { fprintf(stderr, "nothing changed: bound again\n"); return 1; }
    uint64_t c1 = run(1); bound = 0;
    uint64_t c0 = run(0); if (c0 != bound) { fprintf(stderr, "DM_VK_VB_MERGE=0: a call with several bindings\n"); return 1; }
    printf("calls: one a run %llu, one a binding %llu\n", (unsigned long long)c1, (unsigned long long)c0);
    return bad || c1 >= c0;
}
'''


@unittest.skipUnless(shutil.which('cc') or shutil.which('clang'), 'a C compiler')
class VertexBinds(unittest.TestCase):
    def test_bindings_after_each_draw(self):
        src = csrc.read(SRC)
        cut = csrc.between(src, 'static int bc_fresh(void) {', '\n', SRC) + '\n' + csrc.function(src, 'static void bind_vbufs(', SRC)
        step = csrc.between(src, '    // vertex buffers\n', '    (void)indexed;', SRC)
        with tempfile.TemporaryDirectory(prefix='nx2a-vk-vb-') as t:
            c = Path(t) / 't.c'; exe = Path(t) / 't'; c.write_text(HARNESS.replace('@CUT@', cut).replace('@STEP@', step), encoding='utf-8')
            r = subprocess.run([shutil.which('cc') or shutil.which('clang'), '-std=gnu11', '-O2', '-Wall', '-Werror', '-I', str(HEADERS), str(c), '-o', str(exe)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == '__main__':
    unittest.main()
