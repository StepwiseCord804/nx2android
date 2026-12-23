// Packed RomFS files (hle_fs.c zf_*): every read against the same file unpacked (test_fs_packed.py). Arguments: <work folder with rom/ (packed) and raw/ (as they were)> <check>
#include "zstd.h"
#include <unistd.h>
static _Atomic int g_unpacked;   // blocks decompressed
static size_t counted(ZSTD_DCtx *d, void *o, size_t on, const void *i, size_t in) { g_unpacked++; return ZSTD_decompressDCtx(d, o, on, i, in); }
#define ZSTD_decompressDCtx counted
#define main plain_main
#include "fs_harness.c"
#undef main
enum { BS = 1 << 18 };
static const char *g_root;
typedef struct { uint8_t *p; size_t n; } raw_t;
static raw_t raw(const char *name) { char p[1200]; snprintf(p, sizeof p, "%s/raw/%s", g_root, name); FILE *f = fopen(p, "rb"); if (!f) { perror(p); exit(2); } fseek(f, 0, SEEK_END); raw_t r; r.n = (size_t)ftell(f); rewind(f); r.p = malloc(r.n + 1); if (fread(r.p, 1, r.n, f) != r.n) exit(2); fclose(f); return r; }
static uint64_t open_rom(const char *name) { char p[256]; uint64_t h = 0; snprintf(p, sizeof p, "rom:/%s", name); CHECK(!h_fs_OpenFile(&h, p, MODE_READ), "open %s", p); return h; }
static void same(uint64_t h, const raw_t *r, uint64_t off, size_t n, uint8_t *b) {
    size_t got = 999, want = off >= r->n ? 0 : n < r->n - off ? n : r->n - off; b[want] = 0xA5; Result e = h_fs_ReadFile(&got, h, (int64_t)off, b, n);
    CHECK(!e && got == want && !memcmp(b, r->p + off, want < r->n ? want : r->n) && b[want] == 0xA5, "read %#llx+%#zx: result %#x, %zu bytes of %zu%s", (unsigned long long)off, n, e, got, want, got == want ? ", other bytes" : "");
}
typedef struct { const char *name; raw_t r; unsigned seed; int reopen, count; } job_t;
static void *random_reads(void *a) {
    job_t *j = a; unsigned s = j->seed; uint8_t *b = malloc(j->r.n + 4 * BS); uint64_t h = open_rom(j->name); int64_t sz = 0; CHECK(!h_fs_GetFileSize(&sz, h) && sz == (int64_t)j->r.n, "size of %s", j->name);
    for (int k = 0; k < j->count; k++) { s = s * 1103515245 + 12345; unsigned x = s >> 8, y = (s = s * 1103515245 + 12345) >> 8; uint64_t off = x % (j->r.n + 100); size_t n = y % 5 == 0 ? y % (6 * BS) : y % 5 == 1 ? (y % 6) * BS : y % 5000;
        if (y % 3 == 0) off -= off % BS;
        same(h, &j->r, off, n, b);
        if (j->reopen && k % 7 == 0) { h_fs_CloseFile(h); h = open_rom(j->name); } }
    h_fs_CloseFile(h); free(b); return NULL;
}
static void reads_ok(void) {
    static const char *const names[] = {"text.bin", "mixed.bin", "exact.bin", "small.txt"};
    for (int i = 0; i < 4; i++) { raw_t r = raw(names[i]); uint8_t *b = malloc(r.n + 4 * BS); uint64_t h = open_rom(names[i]);
        same(h, &r, 0, r.n, b); same(h, &r, 0, r.n + BS, b); same(h, &r, r.n, 10, b); same(h, &r, r.n - 1, 10, b); same(h, &r, r.n + 5, 1, b); same(h, &r, 0, 0, b); if (r.n > BS) { same(h, &r, BS - 1, 2, b); same(h, &r, 1, r.n - 2, b); same(h, &r, BS, r.n - BS, b); }
        h_fs_CloseFile(h); free(b); }
    job_t j[6]; pthread_t t[6];
    for (int i = 0; i < 6; i++) { j[i] = (job_t){names[i % 3], raw(names[i % 3]), 77u + (unsigned)i, i & 1, 400}; pthread_create(&t[i], NULL, random_reads, &j[i]); }
    for (int i = 0; i < 6; i++) pthread_join(t[i], NULL);
    for (int i = 0; i < ZC_N; i++) CHECK(!g_zc[i].refs && g_zc[i].state != 1, "cache slot %d still in use", i);
    CHECK(!g_zj, "a read left on the helpers' list");
}
static void cached(void) {   // two parts of one archive read in turns, small pieces: each block is decompressed once, also when the file is closed and opened again
    raw_t r = raw("text.bin"); uint8_t b[600]; g_unpacked = 0;
    for (int k = 0; k < 200; k++) { uint64_t h = open_rom("text.bin"); same(h, &r, 100 + (uint64_t)k * 500, 500, b); same(h, &r, 3 * BS + (uint64_t)k * 500, 500, b); h_fs_CloseFile(h); }
    CHECK(g_unpacked == 2, "%d blocks decompressed for 400 small reads of 2 blocks", g_unpacked);
}
static void broken(void) {   // block 1 of bad.bin does not decompress: reads that need it fail, the others work, again and again
    raw_t r = raw("bad.bin"); uint8_t *b = malloc(r.n + BS); uint64_t h = open_rom("bad.bin"); size_t got;
    for (int k = 0; k < 40; k++) {
        CHECK(h_fs_ReadFile(&got, h, BS + 5, b, 100) == RES_FAIL, "a small read of the bad block"); CHECK(h_fs_ReadFile(&got, h, 0, b, 5 * BS) == RES_FAIL, "a large read over the bad block");
        same(h, &r, 0, BS, b); same(h, &r, 7, 100, b); same(h, &r, 2 * BS, 3 * BS, b); same(h, &r, 2 * BS + 9, 100, b); }
    h_fs_CloseFile(h);
}
int main(int argc, char **argv) {
    g_root = argv[1]; char p[1200]; snprintf(p, sizeof p, "%s/rom", g_root); setenv("DM_ROMFS", p, 1); setenv("DM_ROMFS_ZSTD", "1", 1); CHECK(!h_fs_MountRom("rom", NULL, 0), "mount");
    if (!strcmp(argv[2], "reads")) reads_ok(); else if (!strcmp(argv[2], "cached")) cached(); else if (!strcmp(argv[2], "broken")) broken(); else return 2;
    return fails != 0;
}
