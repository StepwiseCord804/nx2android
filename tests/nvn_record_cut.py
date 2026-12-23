"""The NVN command recorder and the submission copy cut from hle_nvn.c, with the stubs they need, for test_nvn_record.py (not a test module)."""
import csrc

SRC = 'nxnative/dm/gfx/nvn/hle_nvn.c'

STUBS = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "nvn_obj.h"
#include "nvn_protos.h"
#define NVN(name, ret, ...) static ret h_##name(__VA_ARGS__); static ret h_##name(__VA_ARGS__)
#define NVN_NOPROTO NVN
#define LOG(...) (fprintf(stderr, __VA_ARGS__), fputc('\n', stderr))
#define ONCE_LOG LOG
#define B(x) ((x) & 0xff)
#define CTX(t) ((const tex_t *)(t))
typedef struct { const char *name; uint8_t *base; } module_t;
static module_t *module_of(void *p) { (void)p; return NULL; }
static void crash_addr_str(char *o, size_t n, uint64_t a) { snprintf(o, n, "%llx", (unsigned long long)a); }
static void die(const char *f, ...) { fprintf(stderr, "die: %s\n", f); abort(); }
static struct glpres { uint32_t name; int src[4], dst[4]; const tex_t *win; int mirror; } g_glpres;
uint64_t dm_nvn_frame_count(void) { return 7; }
static struct dpool_base { const void *pool; int base; } g_tpb[16], g_spb[16]; static int g_ntpb, g_nspb;
static int dpool_base(const struct dpool_base *t, int nt, const void *pool) { for (int i = 0; i < nt; i++) if (t[i].pool == pool) return t[i].base; return 0; }
#define __builtin_return_address(x) ((void *)0x1234)
'''


def recorder():
    s = csrc.read(SRC); b = lambda x, y: csrc.between(s, x, y, SRC)
    return (STUBS + b('#define CB(c) ((cmd_t *)(c))', '// ---------- State objects: packed in place') + '#define ST(T, x) ((T *)(x))\n' + csrc.function(s, 'static int blend_adv(blend_st *b) {', SRC)
            + b('NVN(nvnCommandBufferCallCommands,', '// "Deferred" binding') + b('NVN(nvnCommandBufferBindImage,', 'enum { MDI_MAX')
            + b('NVN(nvnCommandBufferGetCommandMemoryUsed,', 'NVN(nvnCommandBufferGetControlMemoryUsed'))


def copy():
    """rec_flat, the buffers and rec_copy"""
    return csrc.between(csrc.read(SRC), 'typedef struct { const uint8_t *p; size_t n; int snap; } flat_run;', 'NVN(nvnQueueSubmitCommands, void,', SRC)


def replay_queue():
    """The replay thread, its queue and QueueSubmitCommands, over the harness's submit_now"""
    s = csrc.read(SRC); b = lambda x, y: csrc.between(s, x, y, SRC)
    return (b('enum { JOB_SUBMIT, JOB_PRESENT }', '// Wait until job `id` has been replayed') + csrc.function(s, 'static int job_wait(uint64_t id, uint64_t timeout_ns) {', SRC)
            + copy() + b('NVN(nvnQueueSubmitCommands, void,', 'static void submit_now(NVNqueue *q, int n, const NVNcommandHandle *h) {'))
