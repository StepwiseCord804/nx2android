// The guest clock of nxnative/dm/host/hle_os.c and the gate dispatch of hle.c on a made-up counter (tests/test_gate_clock.py).
//   vec <Hz>: the numbers entry.S works with and guest_ticks() at some counts, for the test to compare the assembly with   check <Hz>: freezes, the gates' results   race: threads
//   rate <Hz> <real Hz>: which clock a counter that runs at another rate than it says gives   nap: DM_TICK_NAP's sleeps for a thread that waits by either kind of read
#include "hle.h"
#include <stdbool.h>
#include <unistd.h>
static uint64_t g_hz = 19200000, g_real = 0, g_fake; static int g_faking;
static uint64_t mono(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return (uint64_t)t.tv_sec * 1000000000ull + (uint64_t)t.tv_nsec; }
static uint64_t scaled(void) { return (uint64_t)((unsigned __int128)(mono() + 5000000000ull) * (g_real ? g_real : g_hz) / 1000000000u); }
static uint64_t clk_count(void) { return g_faking ? g_fake : scaled(); }
static uint64_t clk_lag_after(uint64_t c) { (void)c; return atomic_load(&dm_gclk.lag); }
static uint64_t clk_hz(void) { return g_hz; }
static int clk_ss(void) { return 0; }
#define DM_CLK_TEST 1
#include HLE_OS_C
#define hle_ent hle_ent_c   // (hle.c declares it itself)
#include HLE_C
struct dm_flags g_flag; __thread _Atomic int dm_host_work; double dm_log_elapsed(void) { return 0; }
pthread_key_t g_key18 = 1; static void *slot18; void dm_tsd_set(pthread_key_t k, const void *v) { if (k == g_key18) slot18 = (void *)v; } void *dm_tsd_get(pthread_key_t k) { (void)k; return slot18; }
void crash_watch_frame(void) {} void *hlecount_wrap(const char *a, const char *b, void *f) { (void)a; (void)b; return f; }
void thr_svc_enter(uint64_t *r, uint64_t pc) { (void)r; (void)pc; } void thr_svc_leave(void) {} void dm_spin_wait(uint64_t a, uint64_t b) { (void)a; (void)b; }
uint64_t svc_dispatch(int n, uint64_t *r, uint64_t o) { (void)n; (void)r; (void)o; return 0; }
uint64_t unimpl_stubs[MAX_STUB]; const struct mach_header_64 _mh_execute_header;
uint8_t *getsectiondata(const struct mach_header_64 *a, const char *b, const char *c, unsigned long *n) { (void)a; (void)b; (void)c; *n = 0; return NULL; }
void dm_guest_clock_advanced(void) {} module_t g_mod[MAX_MOD]; int g_nmod; void svc_alias_range(uint8_t **b, size_t *n, uint64_t *m) { (void)b; (void)n; (void)m; }
void *module_sym(module_t *m, const char *n) { (void)m; (void)n; return NULL; } void *guest_sym(const char *n) { (void)n; return NULL; } void dm_thread_returned(void) {}

#define CHECK(c, ...) do { if (!(c)) { fprintf(stderr, "FAILED %s: ", #c); fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); exit(1); } } while (0)
static _Atomic uint64_t g_top; static _Atomic int g_stop;
static void *reader(void *arg) {
    unsigned k = (unsigned)(uintptr_t)arg;
    while (!atomic_load(&g_stop)) {
        uint64_t lo = atomic_load(&g_top), regs[102], v; k++;
        if (k % 3 == 0) v = guest_ticks(0); else if (k % 3 == 1) v = guest_ns() * 12 / 625; else { gate_dispatch(0x1010, regs); v = regs[5]; }
        CHECK(v >= lo, "read kind %u went back by %llu ticks", k % 3, (unsigned long long)(lo - v));
        while (v > lo && !atomic_compare_exchange_weak(&g_top, &lo, v)) {}
    }
    return NULL;
}
int main(int argc, char **argv) {
    const char *mode = argv[1]; if (argc > 2) g_hz = strtoull(argv[2], 0, 0); if (argc > 3) g_real = strtoull(argv[3], 0, 0);
    gate_register(0x1010, "cntpct", 5, 0);
    uint64_t was = guest_ns(); guest_clock_init(); uint64_t now = guest_ns();
    int fast = !(atomic_load(&dm_gclk.lag) >> 63);
    if (!strcmp(mode, "rate")) { puts(fast ? "counter" : "clock_gettime"); return 0; }
    if (!strcmp(mode, "nap")) {
        CHECK(!fast, "the short paths are on: entry.S would answer the reads, and none would sleep");
        for (int k = 0; k < 2; k++) {
            int naps = 0; uint64_t regs[102], t0 = mono(), last = t0, t;
            do { if (k) h_os_GetSystemTick(); else gate_dispatch(0x1010, regs); t = mono(); naps += t - last > 400000; last = t; } while (t - t0 < 40000000);
            printf("%d\n", naps);
        }
        return 0;
    }
    CHECK(fast && now >= was && now - was < 2000000000ull, "fast %d, moved %lld ns", fast, (long long)(now - was));
    if (!strcmp(mode, "vec")) {
        uint64_t lag = atomic_load(&dm_gclk.lag); g_faking = 1;
        printf("%llu %llu %llu %llu %llu %d\n", (unsigned long long)lag, (unsigned long long)dm_gclk.hash, (unsigned long long)dm_gclk.whole, (unsigned long long)dm_gclk.frac, (unsigned long long)dm_gclk.div625, DM_GATE_BITS);
        for (uint64_t i = 0, d = 0; i < 400; i++, d = i < 100 ? d + 1 : d + d / 13 + 1) { if (d / g_hz > 40000000) break;   // up to more than a year
            g_fake = lag + d; CHECK(guest_ticks(0) == guest_ns() * 12 / 625, "guest_ticks and guest_ns differ at %llu", (unsigned long long)d); printf("%llu %llu\n", (unsigned long long)g_fake, (unsigned long long)guest_ticks(0)); }
        return 0;
    }
    if (!strcmp(mode, "race")) {
        pthread_t t[3]; for (uintptr_t i = 0; i < 3; i++) pthread_create(&t[i], NULL, reader, (void *)i);
        for (int i = 0; i < 4000; i++) { guest_clock_freeze_for(i & 1, 1); if (i % 7 == 0) usleep(100); guest_clock_freeze_for(i & 1, 0); if (i % 5 == 0) usleep(50); }
        atomic_store(&g_stop, 1); for (int i = 0; i < 3; i++) pthread_join(t[i], NULL);
        return 0;
    }
    g_faking = 1; g_fake = atomic_load(&dm_gclk.lag) + 77 * g_hz;
    uint64_t t0 = guest_ns(); CHECK(t0 > 76999999990 && t0 <= 77000000000, "%llu", (unsigned long long)t0);
    guest_clock_freeze_for(0, 1); g_fake += 5 * g_hz; CHECK(guest_ns() == t0 && guest_ticks(0) == t0 * 12 / 625, "frozen, yet %lld ns on", (long long)(guest_ns() - t0));
    guest_clock_freeze_for(2, 1); guest_clock_freeze_for(0, 0); CHECK(guest_ns() == t0, "one of two reasons lifted");
    guest_clock_freeze_for(2, 0); CHECK(guest_ns() == t0, "goes on from another time: %lld ns", (long long)(guest_ns() - t0));
    g_fake += g_hz; CHECK(guest_ns() - t0 > 999999990 && guest_ns() - t0 < 1000000010, "a second is %lld ns", (long long)(guest_ns() - t0));
    // where a gate puts the value: x18 is a slot, x29 / x30 the pair the gate block pushed above the 800-byte frame
    for (int n = 0; n < 32; n++) {
        uint64_t regs[102], want = guest_ticks(0); for (int i = 0; i < 102; i++) regs[i] = 0xAB00 + (uint64_t)i; slot18 = (void *)0x18;
        gate_register(0x2010 + 32 * (uint64_t)n, n & 1 ? "cntvct" : "cntpct", n, 0); gate_dispatch(0x2010 + 32 * (uint64_t)n, regs);
        int at = n == 18 || n == 31 ? -1 : n > 28 ? 100 + n - 29 : n;
        for (int i = 0; i < 102; i++) CHECK(regs[i] == (i == at ? want : 0xAB00 + (uint64_t)i), "mrs x%d: frame word %d", n, i);
        CHECK((uint64_t)slot18 == (n == 18 ? want : 0x18), "mrs x%d: the x18 slot", n);
    }
    return 0;
}
