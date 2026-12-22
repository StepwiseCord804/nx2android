// hle_thread.c itself (HLE_THREAD_C, a copy beside a stub dm_uc.h) on host threads, with the SDK's user-mode halves of its mutex and condition variable (test_thread_wakes.py).
// No argument: the deterministic checks. "stress": every wait kind at once for a second, checked for lost wakes and broken mutual exclusion.
#include "dm.h"
#include <pthread.h>
#include <pthread/qos.h>
#include <stdatomic.h>
#include <unistd.h>
static int signal_seen(pthread_cond_t *cv);
#define pthread_cond_signal(cv) signal_seen(cv)
#include HLE_THREAD_C
#undef pthread_cond_signal

struct dm_flags g_flag; __thread _Atomic int dm_host_work; pthread_key_t g_key18;
double dm_log_elapsed(void) { return 0; }
#undef dm_tsd_get
void *dm_tsd_get(pthread_key_t k) { return pthread_getspecific(k); }
void crash_thread_init(void) {}
void guest_thread_init(void) {}
void *guest_sym(const char *n) { (void)n; return NULL; }
module_t *module_of(const void *p) { (void)p; return NULL; }
void dm_backtrace(uint64_t fp) { (void)fp; }
int crash_addr_str(char *b, size_t n, uint64_t a) { return snprintf(b, n, "%#llx", (unsigned long long)a); }
uint64_t crash_code_addr(uint64_t a) { return a; }
void crash_thread_name(unsigned t, char *b, size_t n) { (void)t; if (n) b[0] = 0; }
uint64_t now_ns(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec; }
uint64_t guest_ns(void) { return now_ns(); }
int dm_detclock_enabled(void) { return 0; }
uint64_t dm_bigstack_call(uint64_t (*fn)(void *), void *arg) { return fn(arg); }
int pthread_set_qos_class_self_np(qos_class_t q, int rel) { (void)q; (void)rel; return 0; }
int pthread_get_qos_class_np(pthread_t t, qos_class_t *q, int *rel) { (void)t; *q = QOS_CLASS_DEFAULT; *rel = 0; return 0; }
kern_return_t thread_info(thread_act_t t, thread_flavor_t f, thread_info_t o, mach_msg_type_number_t *n) { (void)t; (void)f; (void)o; (void)n; return KERN_FAILURE; }
kern_return_t thread_suspend(thread_act_t t) { (void)t; return KERN_FAILURE; }
kern_return_t thread_resume(thread_act_t t) { (void)t; return KERN_FAILURE; }
kern_return_t thread_get_state(thread_act_t t, thread_flavor_t f, thread_state_t o, mach_msg_type_number_t *n) { (void)t; (void)f; (void)o; (void)n; return KERN_FAILURE; }
kern_return_t task_threads(task_t t, thread_act_array_t *l, mach_msg_type_number_t *n) { (void)t; (void)l; (void)n; return KERN_FAILURE; }
mach_port_t mach_task_self(void) { return 0; }
mach_port_t mach_thread_self(void) { return 0; }
mach_port_t pthread_mach_thread_np(pthread_t t) { (void)t; return 0; }
kern_return_t mach_port_deallocate(task_t t, mach_port_t n) { (void)t; (void)n; return 0; }
kern_return_t vm_deallocate(task_t t, vm_address_t a, vm_size_t s) { (void)t; (void)a; (void)s; return 0; }
kern_return_t vm_read_overwrite(task_t t, vm_address_t a, vm_size_t n, vm_address_t d, vm_size_t *o) { (void)t; memcpy((void *)d, (void *)a, n); *o = n; return 0; }
void dm_thread_enter(uint64_t e, uint64_t a, uint64_t sp) { (void)sp; ((void (*)(uint64_t))(uintptr_t)e)(a); uint64_t r[31] = {0}; svc_thread(0x0A, r); abort(); }

#define CHECK(c) do { if (!(c)) { fprintf(stderr, "FAIL line %d: %s\n", __LINE__, #c); exit(1); } } while (0)
// Whether the caller still holds G at a signal: a lock held by another thread is let go within the half second, one held by the caller never is
static _Atomic int g_free, g_held, g_watch;
static int signal_seen(pthread_cond_t *cv) {
    if (atomic_load(&g_watch)) { uint64_t t0 = now_ns(); int free_ = 0;
        while (!free_ && now_ns() - t0 < 500000000ull) { if (!pthread_mutex_trylock(&G)) { free_ = 1; pthread_mutex_unlock(&G); } else sched_yield(); }
        atomic_fetch_add(free_ ? &g_free : &g_held, 1); }
    return pthread_cond_signal(cv);
}
typedef struct { _Atomic uint32_t w; } gmtx; typedef struct { _Atomic uint32_t k; } gcv;
static uint64_t svc(int n, uint64_t a, uint64_t b, uint64_t c, uint64_t d) { uint64_t r[31] = {a, b, c, d}; svc_thread(n, r); return r[0]; }
static void glock(gmtx *m) { uint32_t me = thr_cur_handle();
    for (;;) { uint32_t v = 0; if (atomic_compare_exchange_strong(&m->w, &v, me)) return;
        if (!(v & WAITERS_BIT) && !atomic_compare_exchange_strong(&m->w, &v, v | WAITERS_BIT)) continue;
        svc(0x1A, v & ~WAITERS_BIT, (uint64_t)&m->w, me, 0); if ((atomic_load(&m->w) & ~WAITERS_BIT) == me) return; } }
static void gunlock(gmtx *m) { uint32_t v = thr_cur_handle(); if (!atomic_compare_exchange_strong(&m->w, &v, 0)) svc(0x1B, (uint64_t)&m->w, 0, 0, 0); }
static int gwait(gcv *c, gmtx *m, int64_t ns) { uint64_t r = svc(0x1C, (uint64_t)&m->w, (uint64_t)&c->k, thr_cur_handle(), (uint64_t)ns); if (r) glock(m); return r != 0; }
static void gwake(gcv *c, int n) { if (atomic_load(&c->k)) svc(0x1D, (uint64_t)&c->k, (uint64_t)(int64_t)n, 0, 0); }
static uint32_t gthread(void (*f)(uint64_t), uint64_t a, int prio) { uint64_t r[31] = {0, (uint64_t)(uintptr_t)f, a, 0, (uint64_t)prio, 0}; svc_thread(0x08, r); uint32_t h = (uint32_t)r[1]; CHECK(!svc(0x09, h, 0, 0, 0)); return h; }
static void join_close(uint32_t h) { uint32_t hs[1] = {h}; uint64_t r[31] = {0, (uint64_t)hs, 1, (uint64_t)-1}; svc_thread(0x18, r); CHECK(!r[0]); svc(0x16, h, 0, 0, 0); }
static int waiting(int kind) { int n = 0; G_lock(); for (thr_t *t = g_all; t; t = t->all) n += t->wkind == kind; pthread_mutex_unlock(&G); return n; }
static void until_waiting(int kind, int n) { uint64_t t0 = now_ns(); while (waiting(kind) != n) { CHECK(now_ns() - t0 < 10000000000ull); usleep(200); } usleep(20000); }   // (and parked: past the spin)

static gmtx M; static gcv C; static _Atomic uint32_t A; static uint32_t g_evw, g_evr;
static int g_order[64]; static int g_norder;
static void w_cond(uint64_t i) { glock(&M); gwait(&C, &M, -1); g_order[g_norder++] = (int)i; gunlock(&M); }
static void w_addr(uint64_t i) { (void)i; CHECK(!svc(0x34, (uint64_t)&A, 2, 0, (uint64_t)-1)); }
static void w_event(uint64_t i) { (void)i; uint32_t hs[1] = {g_evr}; uint64_t r[31] = {0, (uint64_t)hs, 1, (uint64_t)-1}; svc_thread(0x18, r); CHECK(!r[0]); }
static void w_none(uint64_t i) { (void)i; }
// Waiters stand in lists by the word they wait on: a wake passes only the threads of its own list, and one that shares it (another word, another wait kind) stays asleep
static uint32_t g_words[4096]; static _Atomic int g_woken; static gmtx PM[48]; static gcv PC[48];
static void w_park(uint64_t i) { glock(&PM[i]); gwait(&PC[i], &PM[i], -1); g_woken++; gunlock(&PM[i]); }
static void w_word(uint64_t a) { CHECK(!svc(0x34, a, 2, 0, (uint64_t)-1)); g_woken++; }
static int list_len(int kind, uint64_t a) { int n = 0; G_lock(); for (thr_t *t = *wq_of(kind, a); t; t = t->next) { CHECK(*t->link == t); n++; } pthread_mutex_unlock(&G); return n; }
static void woken(int n) { uint64_t t0 = now_ns(); while (g_woken < n) { CHECK(now_ns() - t0 < 10000000000ull); usleep(200); } usleep(20000); CHECK(g_woken == n); }
static void lists(void) {
    uint32_t h[48], x[3]; for (int i = 0; i < 48; i++) h[i] = gthread(w_park, (uint64_t)i, 44);
    until_waiting(2, 48); int all = 0, top = 0; for (int i = 0; i < NWQ + 1; i++) { int n = 0; for (thr_t *t = g_wq[i]; t; t = t->next) n++; all += n; if (n > top) top = n; }
    fprintf(stderr, "48 parked threads: the longest list has %d\n", top); CHECK(all == 48 && top <= 12);
    // two words of one list, and the second again as a condition variable's key (a signal of the wrong kind)
    uint64_t a = (uint64_t)&g_words[0], b = 0; for (int i = 1; i < 4096 && !b; i++) if (wq_of(3, (uint64_t)&g_words[i]) == wq_of(3, a)) b = (uint64_t)&g_words[i];
    CHECK(b); int before = list_len(3, a);
    x[0] = gthread(w_word, a, 44); x[1] = gthread(w_word, b, 44); x[2] = gthread(w_word, a, 44); until_waiting(3, 3); CHECK(list_len(3, a) == before + 3);
    svc(0x1D, b, 0, 0, 0); svc(0x1B, b, 0, 0, 0); woken(0); svc(0x35, b, 0, 0, 1); woken(1); join_close(x[1]); CHECK(list_len(3, a) == before + 2);
    svc(0x35, a, 0, 0, 0); woken(3); join_close(x[0]); join_close(x[2]); CHECK(list_len(3, a) == before);
    for (int i = 47; i >= 0; i--) { gwake(&PC[i], 1); join_close(h[i]); }
    for (int i = 0; i < NWQ + 1; i++) CHECK(!g_wq[i]);
}
static int late(void) { const char *e = getenv("DM_SVC_WAKE_LATE"); return !(e && !atoi(e)); }   // 0: every signal under G
#define NW 9   // more than MAX_WK: the wakes past it are signalled under G
static void wakes(void) {
    uint32_t h[NW];
    // a broadcast to an address, an event: the signals go out after G is let go (the first MAX_WK of one hold)
    for (int k = 0; k < 2; k++) {
        for (int i = 0; i < NW; i++) h[i] = gthread(k ? w_event : w_addr, (uint64_t)i, 44);
        until_waiting(k ? 4 : 3, NW); atomic_store(&g_free, 0); atomic_store(&g_held, 0); atomic_store(&g_watch, 1);
        if (k) svc(0x11, g_evw, 0, 0, 0); else svc(0x35, (uint64_t)&A, 0, 0, 0);
        atomic_store(&g_watch, 0); fprintf(stderr, "%s: %d signals with G free, %d under it\n", k ? "event" : "address", g_free, g_held);
        CHECK(g_free == (late() ? 8 : 0) && g_held == NW - g_free);
        for (int i = 0; i < NW; i++) join_close(h[i]);
        svc(0x12, g_evw, 0, 0, 0);
    }
    // a lock handed over by a condition wait: its signal goes out before the caller itself sleeps
    glock(&M); h[0] = gthread(w_cond, 0, 44); until_waiting(1, 1); atomic_store(&g_free, 0); atomic_store(&g_held, 0); atomic_store(&g_watch, 1);
    g_norder = 0; gwait(&C, &M, 50000000); atomic_store(&g_watch, 0); CHECK(late() ? g_free >= 1 && !g_held : g_held >= 1 && !g_free); gwake(&C, 0); gunlock(&M); join_close(h[0]);
    // kernel order: lower priority number first, then first come
    static const int prio[6] = {50, 44, 60, 44, 50, 40}, want[6] = {5, 1, 3, 0, 4, 2}; g_norder = 0;
    for (int i = 0; i < 6; i++) { h[i] = gthread(w_cond, (uint64_t)i, prio[i]); until_waiting(2, i + 1); }
    glock(&M); gwake(&C, 0); gunlock(&M); for (int i = 0; i < 6; i++) join_close(h[i]);
    for (int i = 0; i < 6; i++) CHECK(g_order[i] == want[i]);
    lists();
    // an exited thread's object stays one (a late signal may still reach it) and is used again, cleared
    h[0] = gthread(w_none, 0, 44); G_lock(); thr_t *t = h_get(h[0], O_THREAD); G_unlock(); join_close(h[0]);
    int pooled = 0; G_lock(); for (thr_t *p = g_thr_pool; p; p = p->all) pooled |= p == t; G_unlock(); CHECK(pooled);
    pthread_cond_signal(&t->cv);
    t = thr_new(); CHECK(!t->handle && !t->woke && !t->exited && !t->closed && !t->started && !t->all && !t->next);
}

// ---- stress: a job system on one mutex and two condition variables, a semaphore on an address, events, timed waits, threads that come and go
static _Atomic int stop; static gmtx SM; static gcv SJ, SD; static int gen, left_; static long inside; static _Atomic long rounds, sems, evs, lives; static _Atomic uint32_t sem;
static void s_worker(uint64_t a) { (void)a; int seen = 0; for (;;) { glock(&SM); CHECK(!inside++); inside--; while (gen == seen && gen >= 0) gwait(&SJ, &SM, seen & 1 ? 300000 : -1); int g = gen; seen = g; gunlock(&SM);
    if (g < 0) return; glock(&SM); if (!--left_) gwake(&SD, 1); gunlock(&SM); } }
static void s_producer(uint64_t a) { (void)a; for (int g = 1; !stop; g++) { glock(&SM); gen = g; left_ = 3; gwake(&SJ, 0); while (left_) CHECK(!gwait(&SD, &SM, 10000000000ll)); gunlock(&SM); rounds++; if (!(g & 7)) svc(0x0B, 60000, 0, 0, 0); }
    glock(&SM); gen = -1; gwake(&SJ, 0); gunlock(&SM); }
static void s_post(uint64_t a) { (void)a; while (!stop) { while (!stop && (int32_t)atomic_load(&sem) > 4) svc(0x0B, 30000, 0, 0, 0); for (;;) { uint32_t v = atomic_load(&sem); if (!svc(0x35, (uint64_t)&sem, 1, v, 1)) break; } } }
static void s_take(uint64_t a) { (void)a; while (!stop) { uint32_t v = atomic_load(&sem); if ((int32_t)v > 0) { if (atomic_compare_exchange_strong(&sem, &v, v - 1)) sems++; } else svc(0x34, (uint64_t)&sem, 0, 1, 2000000); } }
static void s_ev(uint64_t a) { while (!stop) { if (a) { svc(0x11, g_evw, 0, 0, 0); svc(0x0B, 40000, 0, 0, 0); } else { uint32_t hs[1] = {g_evr}; uint64_t r[31] = {0, (uint64_t)hs, 1, 5000000}; svc_thread(0x18, r); if (!r[0]) { svc(0x17, g_evr, 0, 0, 0); evs++; } } } }
static void s_live(uint64_t a) { (void)a; while (!stop) { join_close(gthread(w_none, 0, 44)); lives++; } }
int main(int argc, char **argv) {
    (void)argv; setbuf(stderr, NULL); pthread_key_create(&g_key18, NULL); svc_thread_main_init();
    { uint64_t r[31] = {0}; svc_thread(0x45, r); g_evw = (uint32_t)r[1]; g_evr = (uint32_t)r[2]; }
    if (argc < 2) { wakes(); return 0; }
    void (*f[9])(uint64_t) = {s_worker, s_worker, s_worker, s_producer, s_post, s_take, s_ev, s_ev, s_live}; uint32_t h[9];
    for (int i = 0; i < 9; i++) h[i] = gthread(f[i], (uint64_t)(i == 6), 40 + i);
    usleep(1000000); atomic_store(&stop, 1); for (int i = 0; i < 9; i++) join_close(h[i]);
    fprintf(stderr, "rounds %ld, semaphore %ld, events %ld, threads %ld\n", rounds, sems, evs, lives); CHECK(rounds > 50 && sems > 50 && evs > 50 && lives > 50);
    return 0;
}
