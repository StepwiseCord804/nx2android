// Fixture for test_vk_tex_changes.py. Production code replaces the markers: the texture registry, the change list and the eviction (gfx_vk_tex.c), the view cache,
// the stage set memos and stage_set (gfx_vk_exec.c). The images and views here are plain records, so a set can be checked against a fresh lookup of each binding.
#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "runtime.h"
#include "nvn_hmap.h"
#include "gfx_vk_slot.h"
#undef assert
#define assert(x) do { if (!(x)) { fprintf(stderr, "line %d: %s\n", __LINE__, #x); exit(1); } } while (0)
#define LOG(...) do { if (0) fprintf(stderr, __VA_ARGS__); } while (0)
#define die(...) abort()
#define DM_GAME_TEX_DYN_SLOTS 0
#define gettid() 0
#define SB_ALIGN 256
vkdev_t V;
#define DEFINE(f) PFN_##f f;
VK_FNS(DEFINE) VK_DEV_FNS(DEFINE)
/* STATE */
static uint64_t g_set_epoch = 1, g_ubolog_key; uint64_t g_tex_frame = 1000, g_ubd_gen; int g_x_texall;
static uint64_t g_c2h[6], g_sseqh[6], g_ssboh[6]; static int g_c2_check; static uint64_t g_c2_checked, g_c2_bad; unsigned g_tbuf_copies;
static int g_x_nosetmemo, g_tracing, g_var_now, g_x_nosetc, g_x_nodrvc, g_x_setverify, g_sub_pass; static uint64_t g_x_logfs; static int g_x_tracepass = -1; static long long g_td_off = -1;
static uint32_t g_draw_binst;
enum { FB_MAX = 32 };
typedef struct { vkimg_t *im; uint32_t lv0, nlv, ly0, nly; int storage; } fbimg_t;
static fbimg_t g_fbimg[3][FB_MAX]; static int g_fbn[3], g_coll_st = -1, g_fb_redirect, g_pass_bar;
static int fb_list_len(int n) { return n < 0 ? 0 : n > FB_MAX ? FB_MAX : n; }
static int fb_copy_on(void) { return 0; }
static uint64_t tick(void) { return 0; }
int vk_readback_ranges(void) { return 0; } void vk_readback_unknown(void) { abort(); }
void vk_gpu_wrote(uint64_t a, uint64_t n) { abort(); } void vk_cross_invalidate(uint64_t a, uint64_t n) { abort(); }
vkpool_t *vk_pool_of(uint64_t a, uint64_t n) { return NULL; } uint32_t vk_pool_gen(void) { return 0; }
int vk_cross_buf(uint64_t a, uint64_t n, VkBuffer *b, VkDeviceSize *o) { abort(); } static void vk_cross(int k, uint64_t a, uint64_t n, const vkpool_t *p) { abort(); }
const void *nvn_sparse_address_pool(uint64_t a, uint64_t n) { return NULL; } uint64_t nvn_sparse_gen(void) { return 0; }
int nvn_sparse_address_translate(uint64_t a, uint64_t n, uint64_t *p) { return 0; } uint64_t nvn_sparse_address_copy(uint64_t a, void *d, uint64_t n) { abort(); }
static uint64_t mem_handle(uint64_t h) { abort(); } static uint32_t ubo_word(int a, int b, int c) { abort(); } static uint32_t ubo_tex_raw(int st, const dmsv_bind *b) { abort(); }
static uint64_t c2_handle(int st, int off) { abort(); } static void drv_segment(int st, int bank, uint8_t *d, int dyn) { abort(); }
static void drv_shared(int st, int bank, VkBuffer *b, VkDeviceSize *o, int dyn) { abort(); }
void *vk_scratch(VkDeviceSize n, VkDeviceSize a, VkBuffer *b, VkDeviceSize *o) { abort(); }
void vk_shader_c1(vkshader_t *s, VkBuffer *b, VkDeviceSize *o, VkDeviceSize *n) { abort(); }
VkBuffer vk_support_buffer(void) { return (VkBuffer)3; } VkBuffer vk_zero_buffer(void) { return (VkBuffer)4; }
static int shader_wmem(vkshader_t *s) { return 0; }
static const vkfmt_t RGBA8 = {.vk = VK_FORMAT_R8G8B8A8_UNORM, .bpb = 4}; const vkfmt_t *vk_fmt(int f) { return &RGBA8; } VkFormat vk_int_fmt(uint32_t b, int s) { abort(); }
VkBufferView vk_tbuf_view(const tex_t *t, int s) { abort(); } VkBufferView vk_dummy_tbuf(int s) { return (VkBufferView)5; }
VkSampler vk_dummy_sampler(void) { return (VkSampler)6; }
static VkSampler samp_for(int st, const dmsv_bind *b, uint64_t h, int nearest) { return (VkSampler)(uintptr_t)(0x100 + (h >> 20)); }
static uint64_t g_tex_sseq;
VkImageView vk_dummy_view(int a, int b, int c, int d, int e) { return (VkImageView)7; }
void vk_texdump_note(vkimg_t *im) { }
VkSampler vk_samp_by_id(int id) { abort(); }
static uint64_t jobs, job; uint64_t nvn_jobs_queued(void) { return jobs; } uint64_t nvn_replaying_job(void) { return job; }
static uint64_t g_fence; uint64_t mtl_last_fence(void) { return g_fence; }
#define make_sampler(p) ((VkSampler)8)
/* IMAGES */
static void img_drop(vkimg_t *im);
/* CHANGES */
/* EVICT */
/* REGISTRY */
/* DROP_POOL */
__thread VkFormat vk_view_fmt; __thread uint32_t vk_view_layers = 1, vk_view_lv0, vk_view_nlv = 1, vk_view_ly0; __thread VkImageUsageFlags vk_view_usage;
// An image per texture description over its memory, made at its first lookup as vk_tex_ does; its view is a number of its own, dead once the image is dropped
enum { NVIEW = 1 << 16 }; static uint8_t alive[NVIEW]; static uint32_t nview = 100; static int dropped;
static void img_drop(vkimg_t *im) { alive[(uintptr_t)im->full] = 0; dropped++; free(im); }
static vkimg_t *lookup(const tex_t *t) {
    akey k; memset(&k, 0, sizeof k); k.pool = (uint64_t)(uintptr_t)t->pool; k.off = t->off; k.d = t->d;
    pthread_mutex_lock(&g_img_mu);
    vkimg_t *im = nvn_hm_get(&g_by_key, &k);
    if (!im) { evict_overlaps(k.pool, t->off, (int64_t)t->L.size); im = calloc(1, sizeof *im); assert(im && ++nview < NVIEW);
        im->pool = k.pool; im->off = t->off; im->size = (int64_t)t->L.size; im->full = (VkImageView)(uintptr_t)nview; alive[nview] = 1; nvn_hm_put(&g_by_key, &k, im); imgpool_add(im, &k); }
    im->used = g_tex_frame; pthread_mutex_unlock(&g_img_mu); return im;
}
VkImageView vk_tex_view(const tex_t *t, const view_t *v, int dim, int arr, int attach, vkimg_t **out) { vkimg_t *im = lookup(t); if (out) *out = im; return im->full; }
VkImageView vk_tex_view_as(const tex_t *t, const view_t *v, int dim, int arr, int attach, vkimg_t **out, VkFormat f) { abort(); }
/* VIEWS */
/* SETS */
static void cbuf_desc(int st, const vkshader_t *s, const dmsv_bind *b, VkDescriptorBufferInfo *bi) { *bi = (VkDescriptorBufferInfo){(VkBuffer)9, S.ubo[st][b->reg].addr, 256}; }
/* MEMO */

enum { SLOTS = 6, NSET = 1 << 16 };
static VkImageView set_views[NSET][SLOTS]; static unsigned nset;
VkDescriptorSet vk_alloc_set(VkDescriptorSetLayout l) { assert(++nset < NSET); return (VkDescriptorSet)(uintptr_t)nset; }
static void update_sets(VkDevice d, uint32_t n, const VkWriteDescriptorSet *w, uint32_t nc, const VkCopyDescriptorSet *c) {
    for (uint32_t i = 0; i < n; i++) if (w[i].pImageInfo) set_views[(uintptr_t)w[i].dstSet][w[i].dstBinding - 1] = w[i].pImageInfo->imageView;
}
static dmsv_bind binds[1 + SLOTS]; static vkshader_t shader;
static tex_t tex(uint64_t serial, uint64_t pool, int64_t off, uint32_t w) {
    tex_t t; memset(&t, 0, sizeof t); t.magic = MAGIC('T', 'E', 'X', 0); t.d.target = 1; t.d.format = 1; t.d.width = w; t.d.height = 1; t.L.size = 0x100; t.pool = (pool_t *)(uintptr_t)pool; t.off = off; t.serial = serial; return t;
}
static void bind(int slot, int id) { uint64_t h = (uint64_t)id | 1u << 20; if (S.tex[1][slot] == h) return; g_c2h[1] ^= (S.tex[1][slot] + 1) * (0x9E3779B97F4A7C15ull * (uint64_t)(slot + 1)) ^ (h + 1) * (0x9E3779B97F4A7C15ull * (uint64_t)(slot + 1)); S.tex[1][slot] = h; g_bind_gen[1]++; }
static uint64_t collected(void) { return g_set_hits + g_set_new; }
// One draw's fragment stage; what its set holds must be what looking up each binding now gives, and no view of a dropped image
static void draw(void) {
    uint32_t dofs[96]; S.ubo[1][0].addr += 256; g_ubo_gen[1]++;
    unsigned set = (unsigned)(uintptr_t)stage_set(1, &shader, dofs, NULL); assert(dofs[0] == S.ubo[1][0].addr);
    for (int i = 0; i < SLOTS; i++) {
        const view_t *v; const tex_t *t; int id = (int)(S.tex[1][i] & 0xfffff); VkImageView got = set_views[set][i], want = id && vk_tex_by_id(id, &v, &t) ? lookup(t)->full : (VkImageView)7;
        if (got != want || (got != (VkImageView)7 && !alive[(uintptr_t)got])) { fprintf(stderr, "slot %d id %d: view %u, a fresh lookup gives %u (alive %d)\n", i, id, (unsigned)(uintptr_t)got, (unsigned)(uintptr_t)want, alive[(uintptr_t)got]); exit(1); }
    }
}
static void submission(void) { g_fence++; g_set_epoch++; }
static uint32_t rng = 1; static uint32_t rnd(uint32_t n) { rng ^= rng << 13; rng ^= rng >> 17; rng ^= rng << 5; return rng % n; }

static volatile int stop;
static uint32_t race_id(uint64_t g) { return (uint32_t)(g * 7 % 509 + 1); }   // what the writer registers as change g
static void *race_writer(void *a) { while (!stop) tex_changed(race_id(g_tex_gen)); return a; }

int main(int argc, char **argv) {
    assert(argc == 2); const char *c = argv[1];
    vkUpdateDescriptorSets = update_sets;
    binds[0] = (dmsv_bind){.kind = RK_CBUF, .desc = RD_UBO, .binding = 0}; for (int i = 0; i < SLOTS; i++) binds[1 + i] = (dmsv_bind){.kind = RK_TEX, .desc = RD_SAMPLED, .dim = 1, .binding = (uint16_t)(1 + i), .count = 1, .reg = (int16_t)i, .samp = RS_TEX};
    shader = (vkshader_t){.key = 1, .stage = 1, .dsl = (VkDescriptorSetLayout)2, .b = binds, .nbind = 1 + SLOTS, .ndyn = 1}; shader.dyn[0] = 1;
    uint64_t serial = 0; tex_t t[16]; for (int i = 1; i < 16; i++) { t[i] = tex(++serial, 0x1000, i * 0x100, 1); mtl_reg_tex(i, &t[i], NULL); }
    for (int i = 0; i < SLOTS; i++) bind(i, i + 1);
    draw(); draw(); assert(collected() == 1);
    if (!strcmp(c, "unrelated")) {   // IDs the set does not use: it is kept, however many draws and registrations follow
        for (int i = 0; i < 1000; i++) { tex_t n = tex(++serial, 0x2000, i * 0x100, 1); mtl_reg_tex(300 + i % 200, &n, NULL); draw(); }
        assert(collected() == 1 && g_memo_kept == 1000 && g_tvc_miss == SLOTS);
        for (int i = 0; i < 200; i++) { tex_t n = tex(++serial, 0x3000, i * 0x100, 1); mtl_reg_tex(300 + i, &n, NULL); }   // more than the list is gone through for
        draw(); assert(collected() == 2);
        g_x_texall = 1; tex_t n = tex(++serial, 0x3000, 0, 1); mtl_reg_tex(300, &n, NULL); draw(); assert(collected() == 3);   // DM_VK_X_TEXALL=1: as before
    } else if (!strcmp(c, "same")) {   // the same texture again: no change, and the versions kept for queued jobs stay
        uint64_t g = g_tex_gen; for (int i = 0; i < 10; i++) mtl_reg_tex(3, &t[3], NULL);
        assert(g_tex_gen == g); draw(); assert(collected() == 1);
        job = 5; jobs = 5; tex_t n = tex(++serial, 0x2000, 0, 1); mtl_reg_tex(3, &n, NULL); for (int i = 0; i < 10; i++) mtl_reg_tex(3, &n, NULL);
        const view_t *v; const tex_t *q; assert(vk_tex_by_id(3, &v, &q) && q->serial == t[3].serial); draw();
        job = 6; submission(); assert(vk_tex_by_id(3, &v, &q) && q->serial == n.serial); draw();
        view_t w; memset(&w, 0, sizeof w); g = g_tex_gen; mtl_reg_tex(3, &n, &w); assert(g_tex_gen == g + 1); mtl_reg_tex(3, &n, &w); assert(g_tex_gen == g + 1);   // (a view is part of it)
        w.format = 2; mtl_reg_tex(3, &n, &w); mtl_reg_tex(3, &n, NULL); mtl_reg_tex(3, NULL, NULL); assert(g_tex_gen == g + 4); draw();
    } else if (!strcmp(c, "own")) {   // an ID the set uses, one it found unregistered, and one that shares its bit
        tex_t n = tex(++serial, 0x2000, 0, 1); mtl_reg_tex(4, &n, NULL); draw(); assert(collected() == 2);
        bind(2, 700); draw(); draw(); assert(collected() == 3); mtl_reg_tex(700, &n, NULL); draw(); assert(collected() == 4);
        mtl_reg_tex(4 + 256, &n, NULL); draw(); assert(collected() == 5 && g_tvc_miss == SLOTS + 3);   // collected again to be safe, its views still from the cache (misses: 4, 700 twice)
    } else if (!strcmp(c, "evict")) {   // a new image over old ones: silent unless the open submission's sets hold them
        uint64_t g = g_tex_gen; for (int i = 7; i < 10; i++) lookup(&t[i]);
        g_tex_frame += 60; submission(); draw(); uint64_t n0 = collected(); tex_t n = tex(++serial, 0x1000, 0x700, 2); n.L.size = 0x300; lookup(&n);
        assert(dropped == 3 && g_tex_gen == g); draw(); assert(collected() == n0);
        g_tex_frame += 60; n = tex(++serial, 0x1000, 0x100, 3); n.L.size = 0x200; lookup(&n);   // (60 presents within one submission: does not happen, and is still right)
        assert(dropped == 5 && g_tex_gen == g + 2); draw(); assert(collected() == n0 + 1);
        vk_tex_drop_pool((void *)0x1000); draw(); assert(collected() == n0 + 2);
    } else if (!strcmp(c, "random")) {
        for (int i = 0; i < 60000; i++) {
            uint32_t r = rnd(100);
            if (r >= 90) bind((int)rnd(SLOTS), 1 + (int)rnd(12) + 256 * (int)rnd(3));
            if (r < 8) { int id = 1 + (int)rnd(40) + 256 * (int)rnd(3); tex_t n = tex(++serial, 0x1000 * (1 + rnd(3)), rnd(40) * 0x80, 1 + rnd(2)); mtl_reg_tex(id, rnd(20) ? &n : NULL, NULL); if (rnd(2)) mtl_reg_tex(id, &n, NULL); }
            else if (r < 9) { for (int k = 0, m = (int)rnd(160); k < m; k++) { tex_t n = tex(++serial, 0x9000, 0, 1); mtl_reg_tex(2000 + k, &n, NULL); } }
            else if (r < 10 && !rnd(4)) vk_tex_drop_pool((void *)(uintptr_t)(0x1000 * (1 + rnd(3))));
            else if (r < 16) g_tex_frame += 1 + rnd(30);
            if (!rnd(50)) submission();
            if (nset > NSET - 10 || nview > NVIEW - 10) break;
            draw();
        }
        printf("%llu sets kept over changes, %llu collected, %d images dropped\n", (unsigned long long)g_memo_kept, (unsigned long long)collected(), dropped); assert(g_memo_kept > 1000 && dropped > 1000);
    } else if (!strcmp(c, "race")) {   // the list read while another thread adds to it: an answer "kept" is always true
        pthread_t th; assert(!pthread_create(&th, NULL, race_writer, NULL)); uint64_t kept = 0;
        for (int i = 0; i < 300000; i++) {
            uint64_t now = __atomic_load_n(&g_tex_gen, __ATOMIC_ACQUIRE), n = 1 + rnd(120), gen = now > n + 20 ? now - n : now; uint32_t id = race_id(gen + rnd(200)); uint64_t dep[4] = {0}; dep[id >> 6 & 3] = 1ull << (id & 63);
            int by_id = gen + 32 >= now && vk_tex_kept(gen, now, NULL, (int)id), by_dep = vk_tex_kept(gen, now, dep, 0), hit = 0, bit = 0;
            for (uint64_t g = gen; g < now; g++) if (g >= 16) { hit |= race_id(g) == id; bit |= (race_id(g) & 255) == (id & 255); }
            assert(!(by_id && hit) && !(by_dep && bit)); kept += (uint64_t)(by_id + by_dep);
        }
        stop = 1; pthread_join(th, NULL); assert(kept);
    } else return 2;
    return 0;
}
