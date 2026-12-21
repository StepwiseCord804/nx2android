"""DM_VK_PASS_BARRIER (gfx_vk_exec.c): the barrier before a pass holds back only the fragment stages, and a full one still comes before anything a vertex or
geometry shader could read or overwrite. The real barrier functions and prepare_draw's two checks, driven by a random list of passes against a model."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc      # noqa: E402
import host_cc   # noqa: E402

A = 'nxnative/dm/android/'
HARNESS = r'''
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan_core.h>
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { uint64_t pool; int64_t off, size; int id; } vkimg_t;
typedef struct { int wmem; } vkshader_t;
enum { FB_MAX = 32 };
typedef struct { vkimg_t *im; } fbimg_t;
static fbimg_t g_fbimg[3][FB_MAX]; static int g_fbn[3];
static int fb_list_len(int n) { return n < 0 ? 0 : n > FB_MAX ? FB_MAX : n; }
static struct { vkimg_t *im; } P_att[9];
static struct { vkshader_t *sh[3]; int pass_open; } S;
static struct { int skip_rt; } g_vkst;
static int g_tf_on, g_x_nobar, g_pass_wmem;
static VkCommandBuffer vk_cmd(void) { return VK_NULL_HANDLE; }
static int shader_wmem(vkshader_t *s) { return s && s->wmem; }
static void prune_masked_color(void) {}
enum { NIMG = 100 };
static vkimg_t img[NIMG];
static int fulls, narrows, pending[NIMG], mem_pending, work;   // the model: written since the last full barrier; a pass (any work) since it
static void vkCmdPipelineBarrier(VkCommandBuffer cb, VkPipelineStageFlags src, VkPipelineStageFlags dst, VkDependencyFlags f, uint32_t n, const VkMemoryBarrier *m,
                                 uint32_t nb, const VkBufferMemoryBarrier *b, uint32_t ni, const VkImageMemoryBarrier *i) {
    (void)cb; (void)f; (void)nb; (void)b; (void)ni; (void)i; const VkAccessFlags rw = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
    assert(S.pass_open != 1 && src == VK_PIPELINE_STAGE_ALL_COMMANDS_BIT && n == 1 && m->srcAccessMask == rw && m->dstAccessMask == rw);
    if (dst == VK_PIPELINE_STAGE_ALL_COMMANDS_BIT) { fulls++; memset(pending, 0, sizeof pending); mem_pending = work = 0; return; }
    assert(dst == (VK_PIPELINE_STAGE_EARLY_FRAGMENT_TESTS_BIT | VK_PIPELINE_STAGE_LATE_FRAGMENT_TESTS_BIT | VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT | VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT));
    narrows++;
}
CUTS
static vkimg_t *tgt[9];
static int begin_pass(void) { VkCommandBuffer cb = vk_cmd(); if (S.pass_open) return 1; for (int i = 0; i < 9; i++) P_att[i].im = tgt[i];
    BEGIN_BARRIER
    S.pass_open = 2; return 1; }
static int pass_commit(void) { if (S.pass_open == 2) { S.pass_open = 1; g_pass_wmem = 0; } return 1; }
static void vk_end_pass(void) {
    if (S.pass_open == 1) { pb_pass_end(g_pass_wmem || g_tf_on); work = 1; if (g_pass_wmem || g_tf_on) mem_pending = 1;
        for (int i = 0; i < 9; i++) if (P_att[i].im) pending[P_att[i].im->id] = 1; }
    S.pass_open = 0; }
static int overlap(const vkimg_t *a, const vkimg_t *b) { return a->pool == b->pool && a->off < b->off + b->size && b->off < a->off + a->size; }
static int prepare_draw(void) {
    VkCommandBuffer cb = vk_cmd(); uint32_t pruned_for_draw = 0;
    VERTEX_WRITE
    if (!begin_pass() || !pass_commit()) return 0;
    VERTEX_READ
    (void)cb; assert(S.pass_open == 1);
    if (!g_pass_bar) assert(!work);   // off: every pass begins after a full barrier
    assert(!mem_pending);
    for (int st = 0; st < 3; st += 2) { if (!S.sh[st]) continue;
        if (S.sh[st]->wmem) assert(!work);
        if (g_fbn[st] > FB_MAX) for (int i = 0; i < NIMG; i++) assert(!pending[i]);
        for (int j = 0; j < fb_list_len(g_fbn[st]); j++) for (int i = 0; i < NIMG; i++) assert(!(pending[i] && overlap(&img[i], g_fbimg[st][j].im))); }
    if (g_tf_on) assert(!work);
    for (int st = 0; st < 3; st++) g_pass_wmem |= shader_wmem(S.sh[st]);
    return 1;
}
static void target(int a, int b) { vk_end_pass(); memset(tgt, 0, sizeof tgt); tgt[0] = &img[a]; if (b >= 0) tgt[8] = &img[b]; }
int main(void) {
    static vkshader_t vs, gs, fs;
    for (int i = 0; i < NIMG; i++) img[i] = (vkimg_t){1, i * 0x1000, 0x1000, i};
    img[7].off = img[6].off + 0x800;   // another image over part of 6's memory (and of 7's own place)
    S.sh[0] = &vs; S.sh[1] = &fs;
    // off: full barriers only
    for (int i = 0; i < 10; i++) { target(i, 20); assert(prepare_draw()); }
    assert(narrows == 0 && fulls == 10);
    // on: the first is full (the passes before were not noted), the rest narrow
    vk_end_pass(); g_pass_bar = 1; fulls = 0;
    for (int i = 0; i < 10; i++) { target(i, 20); assert(prepare_draw()); }
    assert(fulls == 1 && narrows == 9 && g_pb_splits == 0);
    // a vertex shader samples a target: one split the first time, then a full barrier in its place and no split
    for (int r = 0; r < 3; r++) { fulls = 0; target(30, -1); g_fbn[0] = 0; assert(prepare_draw()); target(31, -1); g_fbn[0] = 1; g_fbimg[0][0].im = &img[30]; assert(prepare_draw());
        assert(fulls == 1 && g_pb_splits == 1); }
    // more targets than the list holds, then a vertex shader that samples each in turn
    for (int k = NIMG - 1; k >= 0; k -= 7) { g_fbn[0] = 0; for (int i = 0; i < NIMG; i++) { target(i, -1); assert(prepare_draw()); }
        target(20, -1); g_fbn[0] = 1; g_fbimg[0][0].im = &img[k]; assert(prepare_draw()); }
    // a random mix, checked by the model at every draw
    srand(5);
    for (int n = 0; n < 200000; n++) {
        if (n % 20000 == 0) { vk_end_pass(); g_pass_bar = n / 20000 % 4 != 3; }   // (live: switched between submissions)
        if (rand() % 3 == 0) target(rand() % (n % 2000 < 1000 ? 12 : NIMG), rand() % 2 ? rand() % 12 : -1);
        if (!S.pass_open && rand() % 40 == 0) pass_barrier(vk_cmd());   // an NVN barrier
        vs.wmem = rand() % 200 == 0; fs.wmem = rand() % 60 == 0; gs.wmem = rand() % 50 == 0; S.sh[2] = rand() % 10 ? NULL : &gs;
        if (rand() % 300 == 0) { vk_end_pass(); g_tf_on = !g_tf_on; } else if (g_tf_on && rand() % 5 == 0) { vk_end_pass(); g_tf_on = 0; }
        for (int st = 0; st < 3; st += 2) { g_fbn[st] = rand() % 20 ? 0 : rand() % 50 ? 1 + rand() % 3 : FB_MAX + 1; for (int j = 0; j < fb_list_len(g_fbn[st]); j++) g_fbimg[st][j].im = &img[rand() % NIMG]; }
        assert(prepare_draw());   // (what the draw's own pass wrote is not looked at: no barrier before a pass orders that)
    }
    assert(narrows > 10000 && fulls > 1000);
    printf("pass barrier ok: %d narrow, %d full, %d splits\n", narrows, fulls, (int)g_pb_splits); return 0;
}
'''


class PassBarrier(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc') and host_cc.posix(), 'a POSIX host C compiler is required')
    def test_vertex_work_waits_where_it_must(self):
        headers = csrc.REPO / 'nxnative/dm/third_party/vulkan-headers/include'
        src = csrc.unit(A + 'gfx_vk_exec.c')
        cuts = (csrc.function(csrc.read(A + 'gfx_vk_core.c'), 'void vk_img_barrier_all(VkCommandBuffer cb) {').replace('void', 'static void', 1)
                + csrc.between(src, 'typedef struct { const vkimg_t *im; uint64_t pool;', 'static void list_reads(')
                + csrc.between(src, 'static void pb_full(', '// Before a pass that goes on with a depth buffer')
                + csrc.between(src, 'static int pb_vertex_write(', 'static int order_feedback('))
        code = (HARNESS.replace('CUTS', cuts)
                .replace('BEGIN_BARRIER', csrc.between(src, '    if (!g_x_nobar) ', '\n'))
                .replace('VERTEX_WRITE', csrc.between(src, '    if (g_pass_bar && g_pb_since && pb_vertex_write())', '\n'))
                .replace('VERTEX_READ', csrc.between(src, '    if (pb_vertex_read()) {', '    unsigned fb_wm = 0;')))
        with tempfile.TemporaryDirectory(prefix='nx2a-passbar-') as tmp:
            c, exe = Path(tmp) / 'check.c', Path(tmp) / 'check'
            c.write_text(code, encoding='utf-8')
            subprocess.run(['cc', '-std=gnu11', '-O1', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-Wno-sign-compare', '-idirafter', str(headers), str(c), '-o', str(exe)], check=True)
            out = subprocess.run([str(exe)], capture_output=True, text=True, timeout=60)
            self.assertEqual(out.returncode, 0, out.stderr)
            self.assertIn('pass barrier ok', out.stdout)

    def test_the_places_that_lean_on_a_full_barrier(self):
        src = csrc.unit(A + 'gfx_vk_exec.c')
        touch = csrc.function(src, 'static void lrz_touch(')
        self.assertLess(touch.index('if (g_pb_since) { pb_full(cb);'), touch.index('vkCmdCopyImageToBuffer'))   # its copy reads depth the passes before wrote
        end = csrc.function(src, 'void vk_end_pass(void) {')
        self.assertIn('pb_pass_end(g_pass_wmem || g_tf_in_pass || g_gs_fx_pass)', end)
        self.assertLess(end.index('pb_pass_end('), end.index('g_tf_in_pass = 0'))
        self.assertRegex(csrc.function(src, 'static void tf_state('), r'vkCmdCopyBuffer\(cb, g_tfc_buf[^\n]*\n[^\n]*g_pb_need = 1;')
        self.assertRegex(src, r'if \(!g_x_nodispbar\) vk_img_barrier_all\(cb\); else g_pb_need = 1;')
        self.assertRegex(csrc.function(src, 'static void fb_note('), re.escape('(g_pass_bar && g_coll_st != 1)'))
        # a set memo made while the switch was off has no list of the images its vertex stage samples: the switch is read only where every memo goes out of date
        self.assertIn('g_set_epoch++; x_read();', src); self.assertEqual(len(re.findall(r'(?<![\w])x_read\(\);', src)), 1)
        self.assertIn('if (m->epoch != g_set_epoch ||', csrc.function(src, 'static int set_memo_get('))


if __name__ == '__main__':
    unittest.main()
