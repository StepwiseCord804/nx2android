"""NVN command recording and submission (hle_nvn.c): the real code cut out and run against what it has to write, against the way it worked before, and through the replays' reading side."""
import os
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import csrc   # noqa: E402
import host_cc   # noqa: E402
import nvn_record_cut as cut   # noqa: E402

DM = csrc.REPO / 'nxnative/dm'
INC = [f'-I{DM / "gfx/nvn"}', f'-I{DM / "gfx/tex"}', f'-I{DM / "gfx/nvn/include"}']

# Memory is filled with a pattern first, so a byte a recorder leaves out shows
COMMON = r'''
static _Alignas(4096) uint8_t g_mem[16 << 20]; static size_t g_off, g_seg = 65536; static pool_t g_pool = {.mem = g_mem, .size = sizeof g_mem}; static tex_t g_tex[2]; static uint8_t g_ub[4096];
static void more(NVNcommandBuffer *c, NVNcommandBufferMemoryEvent e, size_t min, void *d) { (void)e; (void)min; (void)d; assert(g_off + g_seg <= sizeof g_mem); h_nvnCommandBufferAddCommandMemory(c, (NVNmemoryPool *)&g_pool, (ptrdiff_t)g_off, g_seg); g_off += g_seg; }
static void start(NVNcommandBuffer *c, int fill) {
    memset(g_mem, fill, sizeof g_mem); g_off = 0; for (int i = 0; i < 2; i++) { memset(&g_tex[i], 0x30 + i, sizeof g_tex[i]); g_tex[i].magic = MAGIC('T', 'E', 'X', 0); } for (int i = 0; i < 4096; i++) g_ub[i] = (uint8_t)(i * 7 + 1);
    g_ntpb = g_nspb = 2; g_tpb[1] = (struct dpool_base){(void *)0x9010, 256}; g_spb[1] = (struct dpool_base){(void *)0x9020, 512};
    h_nvnCommandBufferInitialize(c, NULL); h_nvnCommandBufferSetMemoryCallback(c, more);
}
'''

EXPECT_MAIN = COMMON + r'''
#define CASE(name, call) do { uint8_t *p = CB(&cb)->cur; call; uint8_t *e = CB(&cb)->cur; printf(name " %zu ", (size_t)(p - g_mem)); for (; p < e; p++) printf("%02x", *p); putchar('\n'); } while (0)
int main(void) {
    static NVNcommandBuffer cb; NVNcommandBuffer *c = &cb; start(c, 0xA5); more(c, 0, 0, NULL); h_nvnCommandBufferBeginRecording(c); h_nvnCommandBufferBarrier(c, 1);
    uint32_t w[4] = {1, 2, 3, 4}; uint64_t q[8] = {0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88}, th[3] = {0x100001, 0x200002, 0x300003}; float f[4] = {1, 2, 3, 4}; ds_st ds; poly_st po; memset(&ds, 0, sizeof ds); ds.dt = 1; ds.df = 5; memset(&po, 0, sizeof po); po.cull = 2;
    CASE("ubo", h_nvnCommandBufferBindUniformBuffer(c, 1, 2, 0x1234567890, 256));
    CASE("ssbo", h_nvnCommandBufferBindStorageBuffer(c, 4, 3, 0x99, 16));
    CASE("ubos", h_nvnCommandBufferBindUniformBuffers(c, 1, 2, 2, (NVNbufferRange *)q));
    CASE("tex1", h_nvnCommandBufferBindTexture(c, 1, 2, 0x500007));
    CASE("tex3", h_nvnCommandBufferBindTextures(c, 1, 2, 3, th));
    CASE("septex", h_nvnCommandBufferBindSeparateTexture(c, 1, 2, (NVNseparateTextureHandle){9}));
    CASE("sepsamp", h_nvnCommandBufferBindSeparateSampler(c, 1, 2, (NVNseparateSamplerHandle){9 << 20}));
    CASE("image", h_nvnCommandBufferBindImage(c, 5, 1, 12));
    CASE("vb1", h_nvnCommandBufferBindVertexBuffer(c, 3, 0x4000, 64));
    CASE("vb2", h_nvnCommandBufferBindVertexBuffers(c, 1, 2, (NVNbufferRange *)q));
    CASE("attr3", h_nvnCommandBufferBindVertexAttribState(c, 3, (NVNvertexAttribState *)w));
    CASE("attr4", h_nvnCommandBufferBindVertexAttribState(c, 4, (NVNvertexAttribState *)w));
    CASE("attr0", h_nvnCommandBufferBindVertexAttribState(c, 0, NULL));
    CASE("stream2", h_nvnCommandBufferBindVertexStreamState(c, 2, (NVNvertexStreamState *)w));
    CASE("program", h_nvnCommandBufferBindProgram(c, (NVNprogram *)0x7000, 3));
    CASE("ds", h_nvnCommandBufferBindDepthStencilState(c, (NVNdepthStencilState *)&ds));
    CASE("poly", h_nvnCommandBufferBindPolygonState(c, (NVNpolygonState *)&po));
    CASE("arrays", h_nvnCommandBufferDrawArrays(c, 4, 5, 6));
    CASE("arraysinst", h_nvnCommandBufferDrawArraysInstanced(c, 4, 5, 6, 7, 8));
    CASE("arraysind", h_nvnCommandBufferDrawArraysIndirect(c, 4, 0x8888));
    CASE("elements", h_nvnCommandBufferDrawElementsBaseVertex(c, 4, 1, 300, 0x3000, 12));
    CASE("elementsinst", h_nvnCommandBufferDrawElementsInstanced(c, 4, 1, 300, 0x3000, 12, 13, 14));
    CASE("update", h_nvnCommandBufferUpdateUniformBuffer(c, 0x5000, 256, 16, 24, g_ub));
    CASE("scissor", h_nvnCommandBufferSetScissor(c, 1, 2, 3, 4));
    CASE("range", h_nvnCommandBufferSetDepthRange(c, 0.25f, 0.5f));
    CASE("offset", h_nvnCommandBufferSetPolygonOffsetClamp(c, 1, 2, 3));
    CASE("blendcolor", h_nvnCommandBufferSetBlendColor(c, f));
    CASE("clearcolor", h_nvnCommandBufferClearColor(c, 2, f, 15));
    CASE("cleards", h_nvnCommandBufferClearDepthStencil(c, 0.5f, 0x101, 7, 255));
    CASE("ref", h_nvnCommandBufferSetStencilRef(c, 1, 5));
    CASE("call2", h_nvnCommandBufferCallCommands(c, 2, q));
    CASE("dispatch", h_nvnCommandBufferDispatchCompute(c, 1, 2, 3));
    CASE("texpool", h_nvnCommandBufferSetTexturePool(c, (NVNtexturePool *)0x9010));
    CASE("samppool", h_nvnCommandBufferSetSamplerPool(c, (NVNsamplerPool *)0x9020));
    mtl_samp_count = 77;
    CASE("tex1b", h_nvnCommandBufferBindTexture(c, 1, 2, 0x500007));
    CASE("tex2b", h_nvnCommandBufferBindTextures(c, 1, 2, 2, th));
    return 0;
}
'''


def rec(op, fmt, *v):
    b = struct.pack('<' + fmt, *v); b += b'\0' * (-len(b) % 8)
    return struct.pack('<II', op, len(b) + 8) + b


def ops():
    e = csrc.between(csrc.read('nxnative/dm/gfx/nvn/nvn_obj.h'), '    OP_END, OP_JUMP', 'OP_COUNT_'); e = '\n'.join(x.split('//')[0] for x in e.split('\n'))
    return {n.strip(): i for i, n in enumerate(x for x in e.split(',') if x.strip())}


# The same calls on the inline path and on the general one (every call then goes through cmd_alloc), at the same addresses, over different patterns: the records are equal byte for byte
MODES_MAIN = COMMON + r'''
static uint32_t rs; static uint32_t rnd(void) { rs ^= rs << 13; rs ^= rs >> 17; rs ^= rs << 5; return rs; }
static NVNcommandHandle play(NVNcommandBuffer *c, int calls) {
    uint32_t w[16] = {1, 2, 3, 4, 5}; uint64_t q[8] = {1, 2, 3, 4, 5, 6, 7, 8}; float f[64] = {1, 2, 3, 4, 5, 6, 7, 8}; NVNcopyRegion cr = {1, 2, 3, 4, 5, 6}; const NVNtexture *ct[2] = {(NVNtexture *)&g_tex[0], (NVNtexture *)&g_tex[1]};
    h_nvnCommandBufferBeginRecording(c);
    for (int i = 0; i < calls; i++) { uint32_t r = rnd(), a = r >> 8;
        switch (r % 24) {
        case 0: h_nvnCommandBufferBindUniformBuffer(c, 1, a & 7, a, 256); break; case 1: h_nvnCommandBufferBindTexture(c, 1, a & 7, a); break;
        case 2: h_nvnCommandBufferBindVertexBuffers(c, 0, a & 3, (NVNbufferRange *)q); break; case 3: h_nvnCommandBufferBindVertexAttribState(c, a & 15, (NVNvertexAttribState *)w); break;
        case 4: h_nvnCommandBufferBindVertexStreamState(c, a & 7, (NVNvertexStreamState *)w); break; case 5: h_nvnCommandBufferBindProgram(c, (NVNprogram *)(uintptr_t)a, 3); break;
        case 6: h_nvnCommandBufferBindDepthStencilState(c, (NVNdepthStencilState *)q); break; case 7: h_nvnCommandBufferDrawArrays(c, 4, 0, (int)a); break;
        case 8: h_nvnCommandBufferDrawElementsBaseVertex(c, 4, 1, (int)a, a, 3); break; case 9: h_nvnCommandBufferUpdateUniformBuffer(c, a, 256, 0, (a & 127) * 8, g_ub); break;
        case 10: h_nvnCommandBufferSetScissor(c, (int)a, 2, 3, 4); break; case 11: h_nvnCommandBufferSetViewports(c, 0, a % 5, f); break;
        case 12: h_nvnCommandBufferSetDepthRange(c, (float)a, 0.5f); break; case 13: h_nvnCommandBufferSetPolygonOffsetClamp(c, (float)a, 2, 3); break;
        case 14: h_nvnCommandBufferBindTextures(c, 1, 0, a & 7, q); break; case 15: h_nvnCommandBufferSetBlendColor(c, f + (a & 3)); break;
        case 16: h_nvnCommandBufferClearDepthStencil(c, (float)a, 1, 2, 3); break; case 17: h_nvnCommandBufferSetRenderTargets(c, a & 1, ct, NULL, a & 2 ? ct[1] : NULL, NULL); break;
        case 18: h_nvnCommandBufferCopyTextureToTexture(c, ct[0], NULL, &cr, ct[1], NULL, &cr, 0); break; case 19: h_nvnCommandBufferDrawArraysIndirect(c, 4, a | 1); break;
        case 20: h_nvnCommandBufferSetTexturePool(c, (NVNtexturePool *)(uintptr_t)(a & 1 ? 0x9010 : 0x9000)); break; case 21: h_nvnCommandBufferDispatchCompute(c, 1, 2, (int)a); break;
        case 22: h_nvnCommandBufferCallCommands(c, 1, q); break; default: h_nvnCommandBufferBindSeparateTexture(c, 1, 2, (NVNseparateTextureHandle){a}); break; }
    }
    return h_nvnCommandBufferEndRecording(c);
}
static NVNcommandBuffer cb; static uint8_t g_copy[sizeof g_mem];
int main(int argc, char **argv) {
    size_t n = 0; (void)argc; g_seg = (size_t)atoi(argv[1]);
    for (uint32_t seed = 1; seed < 9; seed++) {
        start(&cb, 0xA5); rs = seed; g_rec_slow[0] = 1; NVNcommandHandle h = play(&cb, 6000); uint64_t used = CB(&cb)->used; size_t off = g_off; memcpy(g_copy, g_mem, off);
        start(&cb, 0x5A); rs = seed; g_rec_slow[0] = -1; NVNcommandHandle k = play(&cb, 6000); if (g_rec_slow[0]) return puts("the inline path is off"), 1;
        if (h != k || used != CB(&cb)->used || off != g_off) return printf("seed %u: handle, bytes used or segments differ\n", seed), 1;
        for (const uint8_t *p = (const uint8_t *)(uintptr_t)h;; n++) { op_hdr o; memcpy(&o, p, 8);
            if (o.size < 8 || memcmp(p, g_copy + (p - g_mem), o.size)) return printf("seed %u: record %zu (op %u, size %u) differs\n", seed, n, o.op, o.size), 1;
            if (o.op == OP_END) break; if (o.op == OP_JUMP) memcpy(&p, p + 8, 8); else p += o.size; }
    }
    printf("%zu records\n", n); return 0;
}
'''

VIEWPORT_MAIN = COMMON + r'''
static struct { float vp[16][4]; int has_vp; } S;
static void read_vk(const uint8_t *a) { switch (OP_VIEWPORTS) {
VKCASE
} }
static void read_mtl(const void *a) { switch (OP_VIEWPORTS) {
MTLCASE
} }
int main(int argc, char **argv) {
    static NVNcommandBuffer cb; int full = atoi(argv[1]), cases = 0; (void)argc; float v[64]; for (int i = 0; i < 64; i++) v[i] = 100.0f + i;
    for (int n = 1; n <= 16; n++) for (int first = 0; first + n <= 16; first++, cases++) {
        start(&cb, 0x7F); more(&cb, 0, 0, NULL); h_nvnCommandBufferBeginRecording(&cb); h_nvnCommandBufferBarrier(&cb, 1); uint8_t *p = CB(&cb)->cur; h_nvnCommandBufferSetViewports(&cb, first, n, v);
        op_hdr h; memcpy(&h, p, 8); size_t want = full ? 8 + sizeof(p_viewports) : 16 + 24 * (size_t)n;
        if (h.op != OP_VIEWPORTS || h.size != want || CB(&cb)->cur != p + want) return printf("n %d: %u bytes recorded, %zu expected\n", n, h.size, want), 1;
        const p_viewports *r = (const p_viewports *)(p + 8); for (int i = 0; i < n; i++) if (r->v[i][4] || r->v[i][5]) return printf("near / far not 0\n"), 1;
        for (int k = 0; k < 2; k++) {
            for (int i = 0; i < 64; i++) S.vp[i / 4][i % 4] = -1;
            if (k) read_mtl(p + 8); else read_vk(p + 8);
            for (int i = 0; i < 64; i++) { float e = i / 4 >= first && i / 4 < first + n ? v[i - 4 * first] : -1; if (S.vp[i / 4][i % 4] != e) return printf("%s: first %d n %d: viewport %d is wrong\n", k ? "Metal" : "Vulkan", first, n, i / 4), 1; } }
    }
    printf("%d cases\n", cases); return 0;
}
'''

COPY_MAIN = COMMON + r'''
static size_t old_flat(const uint8_t *p, uint8_t *out, size_t at, int depth) {   // the copy as it was: record by record, every word looked at
    for (;;) { op_hdr hd; memcpy(&hd, p, 8);
        if (hd.op == OP_END) return at; if (hd.op == OP_JUMP) { memcpy(&p, p + 8, 8); continue; }
        if (hd.op == OP_CALL && depth < 8) { uint64_t t; memcpy(&t, p + 8, 8); at = old_flat((const uint8_t *)(uintptr_t)t, out, at, depth + 1); p += hd.size; continue; }
        uint8_t *d = out + at; memcpy(d, p, hd.size); for (uint32_t k = 8; k + 8 <= hd.size; k += 8) { uint64_t v; memcpy(&v, d + k, 8); if (v >= (uintptr_t)p && v < (uintptr_t)p + hd.size) { v += (uintptr_t)d - (uintptr_t)p; memcpy(d + k, &v, 8); } }
        at += hd.size; p += hd.size; }
}
static uint32_t rs = 5; static uint32_t rnd(void) { rs ^= rs << 13; rs ^= rs >> 17; rs ^= rs << 5; return rs; }
static NVNcommandBuffer cb, cb2; static uint8_t g_old[8 << 20];
int main(void) {
    const NVNtexture *ct[2] = {(NVNtexture *)&g_tex[0], (NVNtexture *)&g_tex[1]}; NVNcopyRegion cr = {1, 2, 3, 4, 5, 6}; float f[4] = {1}; size_t bytes = 0, moved = 0;
    for (int round = 0; round < 40; round++) {
        g_seg = round & 1 ? 2048 : 65536; start(&cb, 0xA5); h_nvnCommandBufferInitialize(&cb2, NULL); h_nvnCommandBufferSetMemoryCallback(&cb2, more); NVNcommandHandle sub[5], h[3]; uint64_t out[3];
        for (int i = 0; i < 5; i++) { h_nvnCommandBufferBeginRecording(&cb2); for (int k = 0; k < i; k++) h_nvnCommandBufferBindUniformBuffer(&cb2, 1, k, i, k); if (i) h_nvnCommandBufferCallCommands(&cb2, 1, &sub[i - 1]); if (i == 3) h_nvnCommandBufferClearTexture(&cb2, ct[0], NULL, &cr, f, 15); sub[i] = h_nvnCommandBufferEndRecording(&cb2); }
        for (int i = 0; i < 3; i++) { h_nvnCommandBufferBeginRecording(&cb); int n = (int)(rnd() % 900) * (i != 1);
            for (int k = 0; k < n; k++) switch (rnd() % 8) {
                case 0: h_nvnCommandBufferSetRenderTargets(&cb, 2, ct, NULL, ct[0], NULL); break; case 1: h_nvnCommandBufferCopyTextureToTexture(&cb, ct[0], NULL, &cr, ct[1], NULL, &cr, 0); break;
                case 2: h_nvnCommandBufferCallCommands(&cb, 1, &sub[rnd() % 5]); break; case 3: h_nvnCommandBufferCopyBufferToTexture(&cb, 9, ct[0], NULL, &cr, 0); break; case 4: h_nvnCommandBufferCopyTextureToBuffer(&cb, ct[1], NULL, &cr, 9, 0); break;
                case 5: h_nvnCommandBufferUpdateUniformBuffer(&cb, 1, 2, 3, 64, g_ub); break; default: h_nvnCommandBufferBindTexture(&cb, 1, k & 7, k); }
            h[i] = h_nvnCommandBufferEndRecording(&cb); }
        uint8_t *m = rec_copy(h, 3, out);
        for (int i = 0; i < 3; i++) { size_t n = old_flat((const uint8_t *)(uintptr_t)h[i], g_old, 0, 0); uint8_t *a = (uint8_t *)(uintptr_t)out[i]; op_hdr e; memcpy(&e, a + n, 8);
            if (e.op != OP_END || e.size != 8) return printf("round %d handle %d: no END after %zu bytes\n", round, i, n), 1;
            for (size_t k = 0; k < n; k += 8) { uint64_t x, y; memcpy(&x, a + k, 8); memcpy(&y, g_old + k, 8); int px = x >= (uintptr_t)a && x < (uintptr_t)a + n; if (px) { x -= (uintptr_t)a; y -= (uintptr_t)g_old; moved++; } if (x != y) return printf("round %d handle %d: byte %zu differs\n", round, i, k), 1; }
            bytes += n; }
        copy_put(m);
    }
    printf("%zu bytes, %zu pointers\n", bytes, moved); return !moved;
}
'''

# The real queue and replay thread. Each submission's records carry its number; submit_now, on the replay thread, reads all of them, and those of the submission before (the copies live
# one submission longer), while the game thread records over the same command memory and copies the next. Two more threads take and give back buffers
REUSE_MAIN = r'''
#define pthread_setname_np(n) ((void)0)
static void dm_perf_replay_thread(void) {} static void gfx_enter(void) {} static void gfx_leave(void) {} static uint64_t now_ns(void) { return 1; } static uint64_t mtl_last_fence(void) { return 0; }
uint64_t mtl_present(const tex_t *t, double p, const int c[4]) { (void)t; (void)p; (void)c; return 0; } static _Atomic uint64_t g_nvn_ns;
QUEUE
static void check(const uint8_t *p, uint32_t id, const char *what) {
    uint32_t n = 0; for (;;) { op_hdr h; memcpy(&h, p, 8); if (h.op == OP_END) break; if (h.op != OP_UPDATE_UB || h.size != 24 + 1024) { printf("submission %u (%s): record %u overwritten\n", id, what, n); exit(1); }
        for (uint32_t k = 24; k < h.size; k += 4) { uint32_t v; memcpy(&v, p + k, 4); if (v != id) { printf("submission %u (%s): record %u holds %u's data\n", id, what, n, v); exit(1); } } p += h.size; n++; }
    if (n != 40 + id % 7 * 40) { printf("submission %u (%s): %u records\n", id, what, n); exit(1); }
}
static uint32_t g_done;
static void submit_now(NVNqueue *q, int n, const NVNcommandHandle *h) { (void)q; (void)n; static uint64_t before; uint32_t id = ++g_done; check((const uint8_t *)(uintptr_t)h[0], id, "in replay"); if (before) check((const uint8_t *)(uintptr_t)before, id - 1, "the one before"); before = h[0]; }
static void *churn(void *arg) { uint32_t me = (uint32_t)(uintptr_t)arg; for (uint32_t i = 0; i < 3000; i++) { size_t n = 1000 + (i * 7919 + me) % 200000; uint8_t *m = copy_get(n); memset(m, (int)(me + i), n); if (i % 64 == 0) sched_yield(); for (size_t k = 0; k < n; k += 61) if (m[k] != (uint8_t)(me + i)) { puts("a buffer was given out twice"); exit(1); } copy_put(m); } return NULL; }
#include <sched.h>
int main(void) {
    static NVNcommandBuffer cb; static queue_t q; uint32_t d[256]; pthread_t t[2]; start(&cb, 0); more(&cb, 0, 0, NULL); g_seg = 1 << 20;
    for (uintptr_t i = 0; i < 2; i++) pthread_create(&t[i], NULL, churn, (void *)(i + 1));
    for (uint32_t id = 1; id <= 400; id++) {
        for (int i = 0; i < 256; i++) d[i] = id; h_nvnCommandBufferAddCommandMemory(&cb, (NVNmemoryPool *)&g_pool, 0, 1 << 20);   // the same memory again, as the game that led to the copies
        h_nvnCommandBufferBeginRecording(&cb); for (uint32_t k = 0; k < 40 + id % 7 * 40; k++) h_nvnCommandBufferUpdateUniformBuffer(&cb, k, 0, 0, sizeof d, d);
        NVNcommandHandle h = h_nvnCommandBufferEndRecording(&cb); h_nvnQueueSubmitCommands((NVNqueue *)&q, 1, &h); if (id % 16 == 0) job_wait(id - 3, ~0ull);
    }
    job_wait(400, ~0ull); for (int i = 0; i < 2; i++) pthread_join(t[i], NULL);
    size_t kept = 0; int n = 0; for (int i = 0; i < COPY_KEEP; i++) if (g_copy_free[i]) { n++; kept += g_copy_free[i]->cap; if (g_copy_free[i]->cap > COPY_KEEP_MAX) return puts("too large a buffer kept"), 1; }
    printf("400 submissions, %d buffers kept\n", n); return 0;
}
'''

# Every range the game gives out, against the scan of all segments the function used to make
LENT_MAIN = COMMON + r'''
static uint32_t rs = 9; static uint32_t rnd(void) { rs ^= rs << 13; rs ^= rs >> 17; rs ^= rs << 5; return rs; }
int main(void) {
    static uint8_t want[1 << 16]; int skips = 0, freed = 0; uintptr_t base = 0x100000;
    for (int step = 0; step < 60000; step++) {
        uint32_t r = rnd();
        if (r % 3 == 0) {   // a recording at some guest address overflows: a segment of its origin (or, one in 16, of unknown origin)
            cmd_t o = {.recording = 1}; o.begin = (uint8_t *)(base + (rnd() % 4096) * 64); o.cur = o.begin + (rnd() % 64) * 8; if (rnd() % 16 == 0) o.recording = 0;
            uint8_t *m = hostseg_take(r % 64 ? &o : NULL, HOSTSEG_MIN); for (int i = 0; i < g_nhostseg; i++) if (g_hostseg[i].mem == m) { if (want[i]) return puts("a busy segment was given out"), 1; want[i] = 1; }
        } else {
            uintptr_t lo = base - 8192 + (rnd() % 5000) * 64, hi = lo + 16 + rnd() % (r % 7 ? 2048 : 65536); if (rnd() % 500 == 0) { lo = 0; hi = UINTPTR_MAX; }
            if (g_hostseg_hi <= lo || g_hostseg_lo >= hi) skips++;
            for (int i = 0; i < g_nhostseg; i++) if (want[i] && g_hostseg[i].org_hi > lo && g_hostseg[i].org_lo < hi) { want[i] = 0; freed++; }
            hostseg_release(lo, hi);
        }
        for (int i = 0; i < g_nhostseg; i++) if (g_hostseg[i].busy != want[i]) return printf("step %d: segment %d is %s, the full scan says %s\n", step, i, g_hostseg[i].busy ? "busy" : "free", want[i] ? "busy" : "free"), 1;
    }
    printf("%d released, %d skipped\n", freed, skips); return !(freed > 1000 && skips > 1000);
}
'''

# A submission asks for its thread's kernel time twice. On Android the answer was always 0 and took a /proc file: nothing may be asked there
KERNEL_TIME_MAIN = r'''
#include <stdint.h>
#include <stdio.h>
typedef unsigned mach_port_t, mach_msg_type_number_t; typedef struct { struct { int seconds, microseconds; } system_time; } thread_basic_info_data_t; typedef int *thread_info_t; static int asked;
enum { THREAD_BASIC_INFO = 3, THREAD_BASIC_INFO_COUNT = 10, KERN_SUCCESS = 0 };
static mach_port_t mach_thread_self(void) { return 1; } static mach_port_t mach_task_self(void) { return 2; } static void mach_port_deallocate(mach_port_t a, mach_port_t b) { (void)a; (void)b; }
static int thread_info(mach_port_t t, int f, thread_info_t o, mach_msg_type_number_t *n) { (void)t; (void)f; (void)n; asked++; ((thread_basic_info_data_t *)o)->system_time.seconds = 2; ((thread_basic_info_data_t *)o)->system_time.microseconds = 5; return 0; }
CUT
int main(void) { unsigned long long v = thr_sys_ns(); printf("%llu %d\n", v, asked); return 0; }
'''


@unittest.skipUnless(host_cc.posix(), 'a POSIX host C compiler is required')
class NvnRecord(unittest.TestCase):
    def run_c(self, code, *args, flags=(), env=None):
        with tempfile.TemporaryDirectory(prefix='nx2a-nvn-record-') as t:
            c, exe = Path(t) / 't.c', Path(t) / 't'; c.write_text(code, encoding='utf-8')
            p = subprocess.run(['cc', '-std=gnu11', '-O2', '-w', '-fno-strict-aliasing', *INC, *flags, str(c), '-o', str(exe), '-lpthread'], capture_output=True, text=True, timeout=120); self.assertEqual(p.returncode, 0, p.stderr[-3000:])
            base = {k: v for k, v in os.environ.items() if not k.startswith('DM_')}
            p = subprocess.run([str(exe), *map(str, args)], env=base | (env or {}), capture_output=True, text=True, timeout=120); self.assertEqual(p.returncode, 0, p.stdout[-2000:] + p.stderr[-3000:])
            return p.stdout

    def test_every_call_writes_the_record_the_replays_read(self):
        o = ops(); f16 = struct.pack('<4f', 1, 2, 3, 4); ub = bytes((i * 7 + 1) & 255 for i in range(24)); buf = lambda k, *v: rec(o[k], 'iiQQ', *v)
        handles = lambda k, st, first, seq, *h: rec(o[k], f'iiiiQQ{len(h)}Q', st, first, len(h), 0, 0, seq, *h); st = lambda k, v: rec(o['OP_BIND_STATE'], 'i24s', k, v)
        want = {
            'ubo': buf('OP_BIND_UBO', 1, 2, 0x1234567890, 256), 'ssbo': buf('OP_BIND_SSBO', 4, 3, 0x99, 16), 'ubos': buf('OP_BIND_UBO', 1, 2, 0x11, 0x22) + buf('OP_BIND_UBO', 1, 3, 0x33, 0x44),
            'tex1': rec(o['OP_BIND_TEX1'], 'iiQiiQ', 1, 2, 0x500007, 0, 0, 0), 'tex3': handles('OP_BIND_TEX', 1, 2, 0, 0x100001, 0x200002, 0x300003), 'septex': handles('OP_BIND_TEX', 1, 130, 0, 9),
            'sepsamp': handles('OP_BIND_SAMP', 1, 2, 0, 9 << 20), 'image': handles('OP_BIND_IMG', 5, 1, 0, 12), 'vb1': rec(o['OP_BIND_VBUF'], 'iiQQ', 3, 1, 0x4000, 64), 'vb2': rec(o['OP_BIND_VBUF'], 'ii4Q', 1, 2, 0x11, 0x22, 0x33, 0x44),
            'attr3': rec(o['OP_BIND_VATTR'], 'ii3I', 0, 3, 1, 2, 3), 'attr4': rec(o['OP_BIND_VATTR'], 'ii4I', 0, 4, 1, 2, 3, 4), 'attr0': rec(o['OP_BIND_VATTR'], 'ii', 0, 0), 'stream2': rec(o['OP_BIND_VSTREAM'], 'ii4I', 0, 2, 1, 2, 3, 4),
            'program': rec(o['OP_BIND_PROGRAM'], 'Qi', 0x7000, 3), 'ds': st(5, struct.pack('<Q', 1 | 5 << 2)), 'poly': st(4, struct.pack('<I', 2)),
            'arrays': rec(o['OP_DRAW'], '5i', 4, 5, 6, 1, 0), 'arraysinst': rec(o['OP_DRAW'], '5i', 4, 5, 6, 8, 7), 'arraysind': rec(o['OP_DRAW'], '6iQQ4i', 4, 0, 0, 1, 0, 0, 0x8888, 0, 0, 0, 0, 0),
            'elements': rec(o['OP_DRAW_IDX'], '6iQ', 4, 1, 300, 12, 0, 1, 0x3000), 'elementsinst': rec(o['OP_DRAW_IDX'], '6iQ', 4, 1, 300, 12, 13, 14, 0x3000), 'update': rec(o['OP_UPDATE_UB'], 'QQ24s', 0x5010, 24, ub),
            'scissor': rec(o['OP_SCISSOR'], '4i', 1, 2, 3, 4), 'range': rec(o['OP_DEPTH_RANGE'], 'ff', .25, .5), 'offset': rec(o['OP_POLY_OFFSET'], 'fff', 1, 2, 3), 'blendcolor': rec(o['OP_BLEND_COLOR'], '16s', f16),
            'clearcolor': rec(o['OP_CLEAR_COLOR'], 'ii16s', 2, 15, f16), 'cleards': rec(o['OP_CLEAR_DS'], 'fiii', .5, 1, 7, 255), 'ref': rec(o['OP_STENCIL'], '5i', 1, 0, 0, 5, 2), 'call2': rec(o['OP_CALL'], 'Q', 0x11) + rec(o['OP_CALL'], 'Q', 0x22),
            'dispatch': rec(o['OP_DISPATCH'], '4iQQ', 1, 2, 3, 0, 0x1234, 0), 'texpool': rec(o['OP_SET_TEX_POOL'], 'Q', 0x9010), 'samppool': rec(o['OP_SET_SAMP_POOL'], 'Q', 0x9020),
            'tex1b': rec(o['OP_BIND_TEX1'], 'iiQiiQ', 1, 2, 0x500007, 256, 512, 77), 'tex2b': handles('OP_BIND_TEX', 1, 2, 77, 0x101 | 0x201 << 20, 0x102 | 0x202 << 20)}
        for env in ({}, {'DM_NVN_FAST_REC': '0'}, {'DM_NVN_CMDSTAT': '1'}):
            got = {n: bytes.fromhex(b) for n, _, b in (x.split(' ') for x in self.run_c(cut.recorder() + EXPECT_MAIN, env=env).splitlines())}
            self.assertEqual(got.keys(), want.keys())
            for k in want: self.assertEqual(got[k].hex(), want[k].hex(), (k, env))

    def test_the_inline_path_writes_what_the_general_one_does(self):
        code = cut.recorder() + MODES_MAIN
        for seg in (65536, 4096, 2048): self.assertGreater(int(self.run_c(code, seg).split()[0]), 40000)

    def test_viewports_read_back_by_both_replays(self):
        case = lambda f: next(x for x in csrc.read(f).split('\n') if 'case OP_VIEWPORTS: {' in x)
        code = cut.recorder() + VIEWPORT_MAIN.replace('VKCASE', case('nxnative/dm/android/gfx_vk_exec_walker.inc')).replace('MTLCASE', case('nxnative/dm/gfx/nvn/nvn_mtl.m'))
        for full, env in ((0, {}), (1, {'DM_NVN_SHORT_VP': '0'}), (0, {'DM_NVN_SHORT_VP': '1'}), (0, {'DM_NVN_FAST_REC': '0'})): self.assertEqual(self.run_c(code, full, env=env), '136 cases\n')

    def test_the_submission_copy_is_the_old_one(self):
        for env in ({}, {'DM_NVN_COPY_REUSE': '0'}): self.run_c(cut.recorder() + cut.copy() + COPY_MAIN, env=env)

    def test_no_copy_is_reused_while_the_replay_reads_it(self):
        code = cut.recorder() + COMMON + REUSE_MAIN.replace('QUEUE', cut.replay_queue())
        for flag in (None, 'address', 'thread'):
            if flag and not host_cc._builds('int main(void) { return 0; }\n', f'-fsanitize={flag}'): continue
            for env in ({}, {'DM_NVN_COPY_REUSE': '0'}):
                out = self.run_c(code, flags=[f'-fsanitize={flag}', '-g'] if flag else [], env=env | {'DM_NVN_ASYNC': '1', 'ASAN_OPTIONS': 'detect_leaks=0'})
                self.assertRegex(out, r'400 submissions, [1-4] buffers kept' if not env else '400 submissions, 0 buffers kept')

    def test_a_lent_segment_is_released_as_by_the_full_scan(self):
        self.run_c(cut.recorder() + LENT_MAIN)

    def test_a_submission_asks_android_for_no_kernel_time(self):
        code = KERNEL_TIME_MAIN.replace('CUT', csrc.function(csrc.read(cut.SRC), 'static uint64_t thr_sys_ns(void) {', cut.SRC))
        self.assertEqual(self.run_c(code, flags=['-U__ANDROID__', '-D__ANDROID__=1']), '0 0\n')
        self.assertEqual(self.run_c(code, flags=['-U__ANDROID__']), '2000005000 1\n')


if __name__ == '__main__':
    unittest.main()
