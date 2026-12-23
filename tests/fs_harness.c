// hle_fs.c itself (HLE_FS_C) on host threads, with the Android port's Darwin calls (test_fs_read_only.py). Arguments: <work folder> <check>
#include <limits.h>
#include <stdint.h>
#include <sys/syscall.h>
#include <sys/utsname.h>
#include <time.h>
#include "hle.h"
#undef HLE_FORCE_BIG
#define HLE_FORCE_BIG(mangled, why, ret, cname, ...) static ret cname(__VA_ARGS__)   // no guest stacks here: the take-overs run on the caller's
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <ftw.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <mach/mach.h>
#include <sys/clonefile.h>
#include <sys/stat.h>
#define MACH_PORT_NULL 0
#include FS_COMPAT_C   // darwin_compat.c's clonefile / renamex_np
mach_port_t mach_task_self(void) { return 0; }
kern_return_t vm_region_64(mach_port_t t, vm_address_t *a, vm_size_t *s, int f, vm_region_info_t i, mach_msg_type_number_t *n, mach_port_t *o) { return 1; }
static _Atomic int g_clone_hold, g_cloning;   // hold a save commit inside its clone, with the save lock taken
static int slow_clone(const char *a, const char *b, uint32_t f) {
    if (g_clone_hold) { g_cloning = 1; while (g_clone_hold) usleep(200); }
    return clonefile(a, b, f);
}
#define clonefile(a, b, f) slow_clone(a, b, f)
#include HLE_FS_C
#undef clonefile

struct dm_flags g_flag; uint64_t g_t0_ns; module_t g_mod[MAX_MOD]; int g_nmod;
uint64_t now_ns(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec; }
double dm_log_elapsed(void) { return 0; }
void dm_guest_write_prepare(void *a, size_t n) { (void)a; (void)n; }
int dm_main_imports(const char *p) { (void)p; return 0; }
int dm_mii_standin(const char *d) { (void)d; return 0; }

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; fprintf(stderr, "FAILED: " __VA_ARGS__); fprintf(stderr, "\n"); } } while (0)
static void put(const char *p, const char *s) { FILE *f = fopen(p, "w"); if (!f) { perror(p); exit(2); } fputs(s, f); fclose(f); }
static int reads(const char *path, const char *want) {
    uint64_t h; char b[256] = {0}; size_t n = 0;
    if (h_fs_OpenFile(&h, path, MODE_READ)) return 0;
    Result r = h_fs_ReadFile(&n, h, 0, b, sizeof b - 1); h_fs_CloseFile(h);
    return r == RES_OK && n == strlen(want) && !memcmp(b, want, n);
}
static int count(const char *path, int mode) {
    uint64_t h; int64_t n = -1; if (h_fs_OpenDirectory(&h, path, mode)) return -1;
    if (h_fs_DirCount(&n, h)) n = -1;
    int64_t again = -2; h_fs_DirCount(&again, h); CHECK(again == n, "a second count of %s: %lld, then %lld", path, (long long)n, (long long)again);
    DirectoryEntry e[5]; int64_t k = 0, tot = 0; while (!h_fs_ReadDirectory(&k, e, h, 5) && k) tot += k;
    CHECK(tot == n, "%s mode %d: %lld counted, %lld read", path, mode, (long long)n, (long long)tot);
    h_fs_CloseDirectory(h); return (int)n;
}
enum { DIRS = 24, FILES = 40 };
static void setup(const char *root) {
    char p[1200], b[64]; snprintf(p, sizeof p, "%s/rom", root); mkdir(p, 0755); setenv("DM_ROMFS", p, 1);
    for (int d = 0; d < DIRS; d++) { snprintf(p, sizeof p, "%s/rom/d%d", root, d); mkdir(p, 0755);
        for (int i = 0; i < FILES; i++) { snprintf(p, sizeof p, "%s/rom/d%d/f%d", root, d, i); snprintf(b, sizeof b, "%d/%d", d, i); put(p, b); } }
    snprintf(p, sizeof p, "%s/rom/d0/sub", root); mkdir(p, 0755);
    snprintf(p, sizeof p, "%s/rom/d0/link", root); if (symlink("f1", p)) exit(2);
    snprintf(p, sizeof p, "%s/rom/d0/dlink", root); if (symlink("sub", p)) exit(2);
    snprintf(p, sizeof p, "%s/save", root); mkdir(p, 0755); setenv("DM_SAVE", p, 1);
    snprintf(p, sizeof p, "%s/save/s", root); put(p, "old");
    CHECK(h_fs_MountRom("rom", NULL, 0) == RES_OK, "mount rom"); CHECK(h_fs_MountSave("save", NULL) == RES_OK, "mount save");
}
static void results(void) {
    int32_t t = -1; uint64_t h; int64_t n;
    CHECK(reads("rom:/d3/f7", "3/7") && reads("rom:/d3/../d4/./f8", "4/8") && reads("rom:/d0/link", "0/1"), "RomFS contents");
    CHECK(h_fs_OpenFile(&h, "rom:/d3/F7", MODE_READ) == RES_PATH_NOT_FOUND, "a name in another case is not found");
    CHECK(h_fs_OpenFile(&h, "rom:/nope/f7", MODE_READ) == RES_PATH_NOT_FOUND, "a missing directory");
    CHECK(h_fs_OpenFile(&h, "none:/f7", MODE_READ) == RES_PATH_NOT_FOUND, "a missing mount");
    CHECK(h_fs_OpenFile(&h, "rom:/d3", MODE_READ) == RES_PATH_NOT_FOUND, "a directory is no file");
    CHECK(h_fs_OpenFile(&h, "rom:/d3/f7", MODE_WRITE) == RES_FAIL, "a read-only mount refuses a write");
    CHECK(h_fs_CreateFile("rom:/d3/f7", 1) == RES_PATH_EXISTS && h_fs_CreateFile("rom:/d3/new", 1) == RES_FAIL, "create on a read-only mount");
    CHECK(h_fs_DeleteFile("rom:/d3/f7") == RES_FAIL && reads("rom:/d3/f7", "3/7"), "delete on a read-only mount");
    CHECK(!h_fs_GetEntryType(&t, "rom:/d3") && t == ENT_DIR, "type of a directory"); CHECK(!h_fs_GetEntryType(&t, "rom:/d3/f7") && t == ENT_FILE, "type of a file");
    CHECK(!h_fs_GetEntryType(&t, "rom:/d0/link") && t == ENT_FILE, "type of a link to a file"); CHECK(!h_fs_GetEntryType(&t, "rom:/") && t == ENT_DIR, "type of the root");
    CHECK(h_fs_GetEntryType(&t, "rom:/d3/x") == RES_PATH_NOT_FOUND, "type of a missing file");
    CHECK(count("rom:/", 3) == DIRS && count("rom:/", DIRMODE_FILE) == 0 && count("rom:/d0", DIRMODE_DIR) == 2 && count("rom:/d0", DIRMODE_FILE) == FILES + 1 && count("rom:/d0", 3) == FILES + 3, "directory counts");
    CHECK(h_fs_IsMounted("rom") == 1 && h_fs_IsMounted("ro") == 0 && h_fs_IsPathMounted("save:/s") == 1 && h_fs_IsPathMounted("sav:/s") == 0 && h_fs_IsPathMounted("rom") == 0, "what is mounted");
    CHECK(reads("save:/s", "old") && !h_fs_CreateFile("save:/n", 0) && !h_fs_OpenFile(&h, "save:/n", MODE_WRITE), "the save");
    CHECK(!h_fs_WriteFile(h, 0, "new", 3, NULL) && !h_fs_GetFileSize(&n, h) && n == 3, "a save write"); h_fs_CloseFile(h);
    CHECK(h_fs_RenameFile("save:/n", "rom:/d3/f7") == RES_PATH_EXISTS && h_fs_RenameFile("save:/n", "rom:/x/y") == RES_PATH_NOT_FOUND, "a rename onto a read-only mount");
    CHECK(!h_fs_RenameFile("save:/n", "save:/m") && reads("save:/m", "new") && count("save:/", 3) == 2, "a rename in the save");
    CHECK(!h_fs_Commit("save") && reads("save:/m", "new"), "a commit");
}
static void *commit(void *a) { (void)a; return (void *)(uintptr_t)h_fs_Commit("save"); }
static _Atomic int g_done;
static void *rom_calls(void *a) {   // everything a loader thread asks of the RomFS
    (void)a; int32_t t;
    CHECK(h_fs_IsPathMounted("rom:/d5/f5") && h_fs_IsMounted("rom"), "mounted"); CHECK(reads("rom:/d5/f5", "5/5"), "read"); CHECK(!h_fs_GetEntryType(&t, "rom:/d6"), "type");
    CHECK(count("rom:/d6", 3) == FILES, "count"); CHECK(!h_fs_MountRom("rom", NULL, 0) || 1, "mount"); g_done = 1; return NULL;
}
static void *save_read(void *a) { (void)a; CHECK(reads("save:/s", "old"), "the save after the commit"); g_done = 2; return NULL; }
// 1: the RomFS answers while a save commit is under way; 0: it waits for the commit's end (DM_FS_RO_FAST=0)
static int rom_during_commit(void) {
    pthread_t c, r, s; g_done = 0; g_cloning = 0; g_clone_hold = 1; pthread_create(&c, NULL, commit, NULL); while (!g_cloning) usleep(100);
    pthread_create(&s, NULL, save_read, NULL); usleep(50000); CHECK(g_done == 0, "a save file opened in the middle of a commit");   // save files still wait
    pthread_create(&r, NULL, rom_calls, NULL);
    for (int i = 0; i < 500 && g_done != 1; i++) usleep(1000);
    int free_ = g_done == 1; g_clone_hold = 0; pthread_join(c, NULL); pthread_join(r, NULL); pthread_join(s, NULL); return free_;
}
static _Atomic int g_stop, g_opens;
static void *loader(void *a) {
    unsigned s = (unsigned)(uintptr_t)a * 7919 + 1; char p[64], w[64];
    while (!g_stop) { s = s * 1103515245 + 12345; int d = (int)(s >> 16) % DIRS, i = (int)(s >> 8 & 0xff) % FILES; snprintf(p, sizeof p, "rom:/d%d/f%d", d, i); snprintf(w, sizeof w, "%d/%d", d, i);
        CHECK(reads(p, w), "%s under load", p); g_opens++;
        if (!(s >> 20 & 15)) { snprintf(p, sizeof p, "rom:/d%d", d ? d : 1); CHECK(count(p, 3) == FILES, "%s under load", p); } }
    return NULL;
}
static void *saver(void *a) {   // one writer: each committed state is whole
    (void)a; for (int k = 0; !g_stop; k++) { char v[32]; snprintf(v, sizeof v, "v%d", k); uint64_t h; h_fs_DeleteFile("save:/k");
        CHECK(!h_fs_CreateFile("save:/k", 0) && !h_fs_OpenFile(&h, "save:/k", MODE_WRITE), "save under load"); CHECK(!h_fs_WriteFile(h, 0, v, strlen(v), NULL), "write"); h_fs_CloseFile(h);
        CHECK(!h_fs_Commit("save") && reads("save:/k", v), "commit under load"); }
    return NULL;
}
static void *mounter(void *a) { (void)a; for (int k = 0; !g_stop && k < 200; k++) { char n[32]; snprintf(n, sizeof n, "aoc%d", k); CHECK(!mount(n, getenv("DM_ROMFS"), 1), "mount"); char p[64]; snprintf(p, sizeof p, "%s:/d1/f1", n); CHECK(reads(p, "1/1"), "%s", p); usleep(500); } return NULL; }
static pthread_barrier_t g_bar;
static void *first_lookup(void *a) { char p[64], w[64]; pthread_barrier_wait(&g_bar); for (int d = 0; d < DIRS; d++) { snprintf(p, sizeof p, "rom:/d%d/f2", d); snprintf(w, sizeof w, "%d/2", d); CHECK(reads(p, w), "%s at first lookup", p); } return NULL; }
static void index_once(void) {   // threads that look up a directory for the first time at the same moment index it once
    for (int k = 0; k < 40; k++) {
        memset(g_dir_index, 0, sizeof g_dir_index); pthread_t t[4]; pthread_barrier_init(&g_bar, NULL, 4);
        for (int i = 0; i < 4; i++) pthread_create(&t[i], NULL, first_lookup, NULL);
        for (int i = 0; i < 4; i++) pthread_join(t[i], NULL);
        int n = 0; for (int i = 0; i < DIR_INDEX_SLOTS; i++) for (dir_index *x = g_dir_index[i]; x; x = x->next) n++;
        CHECK(n == DIRS + 1, "%d directory indexes of %d directories", n, DIRS + 1);
    }
}
int main(int argc, char **argv) {
    if (argc < 3) return 2;
    setup(argv[1]);
    if (!strcmp(argv[2], "results")) results();
    else if (!strcmp(argv[2], "commit")) { int want = argc < 4 || atoi(argv[3]); int got = rom_during_commit(); CHECK(got == want, "the RomFS during a save commit: %s", got ? "answered" : "waited"); }
    else if (!strcmp(argv[2], "stress")) {
        pthread_t t[6]; for (int i = 0; i < 4; i++) pthread_create(&t[i], NULL, loader, (void *)(uintptr_t)i); pthread_create(&t[4], NULL, saver, NULL); pthread_create(&t[5], NULL, mounter, NULL);
        usleep(1000000); g_stop = 1; for (int i = 0; i < 6; i++) pthread_join(t[i], NULL); CHECK(g_opens > 100, "only %d opens", g_opens); index_once();
    }
    return fails != 0;
}
