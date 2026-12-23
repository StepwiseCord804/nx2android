// Host common miscellany: guest object side table, monotonic clock, C library imports that none of the modules define.
// (The former 136 HLE entries for nn::os/mem/lmem/C++ ABI have been deleted: the SDK brings its own nn::os, and at load time not one of these entries was resolved and used.)
#include <pthread.h>
#include "hle.h"
#include <mach/mach_time.h>
#include <stdatomic.h>
#include <stddef.h>

// ---------- Side table ----------
#define OM_SIZE (1u << 18)
static struct { const void *k; void *v; } g_om[OM_SIZE];
static pthread_mutex_t g_om_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned om_h(const void *k) { uint64_t x = (uint64_t)k; x ^= x >> 29; x *= 0xbf58476d1ce4e5b9ull; return (unsigned)(x >> 40) & (OM_SIZE - 1); }
void *objmap_get(const void *k) {
    pthread_mutex_lock(&g_om_lock);
    void *r = NULL;
    for (unsigned i = om_h(k);; i = (i + 1) & (OM_SIZE - 1)) {
        if (g_om[i].k == k) { r = g_om[i].v; break; }
        if (!g_om[i].k) break;
    }
    pthread_mutex_unlock(&g_om_lock);
    return r;
}
void objmap_put(const void *k, void *v) {
    pthread_mutex_lock(&g_om_lock);
    for (unsigned i = om_h(k);; i = (i + 1) & (OM_SIZE - 1))
        if (g_om[i].k == k || !g_om[i].k || g_om[i].k == (void *)1) { g_om[i].k = k; g_om[i].v = v; break; }
    pthread_mutex_unlock(&g_om_lock);
}
void *objmap_del(const void *k) {
    pthread_mutex_lock(&g_om_lock);
    void *r = NULL;
    for (unsigned i = om_h(k);; i = (i + 1) & (OM_SIZE - 1)) {
        if (g_om[i].k == k) { r = g_om[i].v; g_om[i].k = (void *)1; g_om[i].v = NULL; break; }
        if (!g_om[i].k) break;
    }
    pthread_mutex_unlock(&g_om_lock);
    return r;
}
uint64_t now_ns(void) {
    static mach_timebase_info_data_t tb;
    if (!tb.denom) mach_timebase_info(&tb);
    return mach_absolute_time() * tb.numer / tb.denom;
}
// Guest clock: the system counters the guest can read (mrs cntpct gate, svc GetSystemTick) all go through here. Default = now_ns().
// Freeze (only for the test driver DM_TICK_HOLD): while frozen the guest clock does not advance ⇒ the game's next tick never comes due; after unfreezing the frozen duration is subtracted, the guest clock is continuous with no jump
// DM_DETCLOCK=<step ns> (for replay / test runs; product runs do not set it = wall clock): from the first present on the guest clock becomes "advance a fixed step per present", not following the wall clock --
// the client's per-frame dt and the server tick catch-up snapshots are both determined by the present count, so frame N in a run is byte-for-byte comparable between two passes of the same replay (the foundation of byte-for-byte picture proof).
// Before the first frame the wall clock is still used (the boot period has waits that poll by time, freezing would hang them); at the switch it continues from the guest clock value at that time, no jump. It does not advance while frozen.
static _Atomic uint64_t g_gfrozen, g_glag, g_gdet, g_guest_frame; static _Atomic int g_gfz, g_gdet_on; static uint64_t g_gdet_step = 1;
uint64_t dm_guest_frame(void) { return atomic_load(&g_guest_frame); }
static int detclock_cfg(void) {
    static int c = -1; if (c < 0) { const char *e = getenv("DM_DETCLOCK"); g_gdet_step = e ? strtoull(e, 0, 0) : 0; c = g_gdet_step > 0; }
    return c;
}
// The clock read straight from the CPU's counter (Android, DM_FAST_CLOCK). A guest clock read used to be a full gate (every register saved and given back) around clock_gettime. The
// vDSO behind that reads this same counter, so once guest_clock_init has checked it the guest clock is (cntvct_el0 - lag) in nanoseconds everywhere: in guest_ns, and in the few
// instructions entry.S runs for a gate that stands for a counter read, with the same arithmetic, so all of them agree to the tick.
// One word holds the state, so a reader never sees half of a change: dm_gclk.lag, in counts, with bit 63 set while the counter is not to be used (not checked, DM_DETCLOCK, or the
// clock is frozen, when a read also has to wait: guest_clock_read_wait). A reader takes it before and after the counter and starts over (entry.S: goes to C) if it changed
#if defined(DM_CLK_TEST)
static uint64_t clk_count(void); static uint64_t clk_lag_after(uint64_t c); static uint64_t clk_hz(void); static int clk_ss(void);   // tests/guest_clock_harness.c
#define CLK_FAST 1
#elif defined(__ANDROID__) && defined(__aarch64__)
#include <sys/auxv.h>
#define CLK_FAST 1
static inline uint64_t clk_count(void) {   // in program order, as clock_gettime reads it
    uint64_t c; if (dm_gclk.ss) __asm__ volatile("mrs %0, S3_3_C14_C0_6" : "=r"(c) :: "memory");   // cntvctss_el0
    else __asm__ volatile("isb\n\tmrs %0, cntvct_el0" : "=r"(c) :: "memory");
    return c; }
// dm_gclk.lag again, not before the counter was read: its address depends on the count (as the kernel's vDSO orders its second look)
static inline uint64_t clk_lag_after(uint64_t c) { uint64_t v; __asm__ volatile("eor %0, %1, %1\n\tldr %0, [%2, %0]" : "=&r"(v) : "r"(c), "r"(&dm_gclk.lag) : "memory"); return v; }
static uint64_t clk_hz(void) { uint64_t f; __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(f)); return f; }
static int clk_ss(void) { return getauxval(AT_HWCAP2) >> 19 & 1; }   // HWCAP2_ECV: cntvctss_el0, the counter read in program order without an isb
#endif
#define CLK_OFF (1ull << 63)
dm_gclk_t dm_gclk = {.lag = CLK_OFF, .hash = DM_GATE_HASH, .div625 = 0x346DC5D63886594Bull};   // x / 625 = the high half of x * div625, >> 7 (exact below 2^66)
_Static_assert(offsetof(dm_gclk_t, lag) == 0 && offsetof(dm_gclk_t, hash) == 8 && offsetof(dm_gclk_t, whole) == 16 && offsetof(dm_gclk_t, frac) == 24 && offsetof(dm_gclk_t, div625) == 32
               && offsetof(dm_gclk_t, ss) == 40, "entry.S reads these");
#ifdef CLK_FAST
static _Atomic int g_clk_on; static uint64_t g_clk_frozen, g_clk_hz;   // the counter is the guest clock's source; the count it is frozen at (under g_gfz_mu)
static uint64_t clk_ns(uint64_t c) { return c * dm_gclk.whole + (uint64_t)((unsigned __int128)c * dm_gclk.frac >> 64); }
static uint64_t clk_of_ns(uint64_t ns) { return (uint64_t)((unsigned __int128)ns * g_clk_hz / 1000000000u) + 1; }   // clk_ns of it is not below ns
static uint64_t clk_guest_ns(void) {
    for (;;) {
        uint64_t w = atomic_load(&dm_gclk.lag);
        if (!(w & CLK_OFF)) { uint64_t c = clk_count(); if (clk_lag_after(c) == w) return clk_ns(c - w); }
        else if (atomic_load(&g_gfz)) return atomic_load(&g_gfrozen);
    }   // (neither: a freeze or its end is a few instructions from done)
}
// The counter and CLOCK_MONOTONIC at one moment: the counter first, so that the clock made from the pair is never behind the one it replaces. The closest of a few tries (a thread
// switch can fall between the two)
static void clk_pair(uint64_t *c, uint64_t *ns) {
    uint64_t best = ~0ull;
    for (int i = 0; i < 16; i++) { uint64_t a = clk_count(), t = now_ns(), b = clk_count(); if (b - a < best) { best = b - a; *c = a; *ns = t; } }
}
static _Atomic int g_clk_seen;   // dm_guest_frame_tick has a pair of the two clocks from this side of the last freeze
static void clk_freeze(int on) {
    if (on) {   // stop the readers first, then take the time: none has read a later one
        uint64_t w = atomic_fetch_or(&dm_gclk.lag, CLK_OFF);
#if defined(__aarch64__)
        __asm__ volatile("dsb ish" ::: "memory");
#endif
        g_clk_frozen = clk_count() - w; atomic_store(&g_gfrozen, clk_ns(g_clk_frozen)); atomic_store(&g_gfz, 1);
    } else { atomic_store(&dm_gclk.lag, clk_count() - g_clk_frozen); atomic_store(&g_gfz, 0); atomic_store(&g_clk_seen, 0); }
}
#endif
static uint64_t wall_guest_ns(void) {
#ifdef CLK_FAST
    if (atomic_load_explicit(&g_clk_on, memory_order_acquire)) return clk_guest_ns();
#endif
    return atomic_load(&g_gfz) ? atomic_load(&g_gfrozen) : now_ns() - atomic_load(&g_glag); }
uint64_t guest_ns(void) { return atomic_load(&g_gdet_on) ? atomic_load(&g_gdet) : wall_guest_ns(); }
int dm_detclock_enabled(void) { return detclock_cfg() && atomic_load(&g_gdet_on); }
void dm_guest_frame_tick(void) {
    crash_watch_frame();
    uint64_t frame = atomic_fetch_add(&g_guest_frame, 1);
#ifdef CLK_FAST
    // The counter goes on while the device is suspended, CLOCK_MONOTONIC does not: no difference to the guest, whose clock is frozen by then (front_android.c hold_sync). Looked at once
    // in a while, so that a log shows it if the device ever slept with the clock running, or if the kernel's clock runs at another rate
    if (!(frame & 1023) && atomic_load(&g_clk_on)) {
        static int64_t base; static int said; uint64_t c, t; clk_pair(&c, &t); int64_t d = (int64_t)(clk_ns(c) - t);
        if (atomic_exchange(&g_clk_seen, 1) && llabs(d - base) > 5000000 && said++ < 8) LOG("guest clock: the counter and CLOCK_MONOTONIC moved %+.1f ms apart in 1024 frames", (double)(d - base) / 1e6);
        base = d; }
#else
    (void)frame;
#endif
    if (!detclock_cfg()) return;
    if (!atomic_load(&g_gdet_on)) {
        atomic_store(&g_gdet, wall_guest_ns()); atomic_store(&g_gdet_on, 1);
        LOG("DM_DETCLOCK: from the first present on, the guest clock advances by presents, step %llu ns", (unsigned long long)g_gdet_step); return;
    }
    if (!atomic_load(&g_gfz)) { atomic_fetch_add(&g_gdet, g_gdet_step); dm_guest_clock_advanced(); }
}
static void guest_clock_freeze_apply(int on) {
#ifdef CLK_FAST
    if (atomic_load(&g_clk_on)) { if (on != atomic_load(&g_gfz)) clk_freeze(on); return; }
#endif
    if (on && !atomic_load(&g_gfz)) { atomic_store(&g_gfrozen, now_ns() - atomic_load(&g_glag)); atomic_store(&g_gfz, 1); }
    else if (!on && atomic_load(&g_gfz)) { atomic_store(&g_glag, now_ns() - atomic_load(&g_gfrozen)); atomic_store(&g_gfz, 0); }
}
// Freezing has several unrelated reasons (0 freeze tick for testing / loading screen, 1 App in background, 2 system keyboard up): freeze if any holds, release only when all are lifted --
// otherwise "switch to background and back while the keyboard is up" would be released early by the unfreeze on returning to foreground
static pthread_mutex_t g_gfz_mu = PTHREAD_MUTEX_INITIALIZER; static unsigned g_gfz_reasons;
// A suspended application does not run: Horizon suspends the whole process out of focus, iOS suspends a background app. The host freezes the guest clock in the background but its
// guest threads go on until they block, so a guest reading the clock twice there saw no time pass. Super Mario Galaxy 2's frame pacing (main+0x5926a8) took the interval between two
// frames as its period, got 0, and the next frame's loop that steps by it (main+0x9abd0) never ended. Guest reads of the system counter (the cntpct gate, svc GetSystemTick) wait while
// the app is in the background (reason 1); host work (dm_host_work: inside a submit or present, which the graphics suspend waits for) reads the frozen clock, as do the other reasons
static pthread_cond_t g_gfz_cv = PTHREAD_COND_INITIALIZER; static _Atomic int g_gfz_bg;
void guest_clock_read_wait(void) {
    if (!atomic_load(&g_gfz_bg) || atomic_load(&dm_host_work)) return;
    pthread_mutex_lock(&g_gfz_mu);
    while (g_gfz_reasons & 2u) pthread_cond_wait(&g_gfz_cv, &g_gfz_mu);
    pthread_mutex_unlock(&g_gfz_mu);
}
static __attribute__((noinline)) uint64_t ticks_slow(uint64_t from) { guest_clock_read_wait(); if (from) dm_tick_nap(from); return guest_ns() * 12 / 625; }   // (apart, so that the read below needs no stack frame)
// A guest read of the system counter, in the Switch's 19.2 MHz ticks: every kind of read ends here or, for a gate, in entry.S with the same arithmetic
uint64_t guest_ticks(uint64_t from) {
#ifdef CLK_FAST
    uint64_t w = atomic_load_explicit(&dm_gclk.lag, memory_order_acquire);
    if (!(w & CLK_OFF)) { uint64_t c = clk_count(); if (clk_lag_after(c) == w) return clk_ns(c - w) * 12 / 625; }
#endif
    return ticks_slow(from);
}
#ifdef CLK_FAST
// The import itself: the SDK's function is one mrs, which costs a rewrite stub and a gate; its callers' relocations come straight here (the SDK's own direct calls still take the gate)
HLE_FORCE_IF("!DM_FAST_CLOCK", "_ZN2nn2os13GetSystemTickEv", "the system counter without a gate", uint64_t, h_os_GetSystemTick, void) { return guest_ticks(1); }   // (1: one place for DM_TICK_NAP, as the SDK's one gate was)
#endif
void guest_clock_freeze_for(int reason, int on) {
    pthread_mutex_lock(&g_gfz_mu);
    if (on) g_gfz_reasons |= 1u << reason; else g_gfz_reasons &= ~(1u << reason);
    guest_clock_freeze_apply(g_gfz_reasons != 0);
    atomic_store(&g_gfz_bg, (g_gfz_reasons & 2u) != 0);
    if (!(g_gfz_reasons & 2u)) pthread_cond_broadcast(&g_gfz_cv);   // after the clock is running again: a released read sees it continue
    pthread_mutex_unlock(&g_gfz_mu);
}
void guest_clock_freeze(int on) { guest_clock_freeze_for(0, on); }
// Before the first guest instruction: use the counter for the guest clock if its stated frequency is the rate it runs at (measured over 5 ms, within 0.5%: a Mac's cntfrq_el0 is not,
// see nvn_entry.S, and boot firmware can leave a wrong one). The clock goes on from the value it has
void guest_clock_init(void) {
#ifdef CLK_FAST
    const char *e = getenv("DM_FAST_CLOCK"); if (atomic_load(&g_clk_on)) return;
    if (e && *e && !atoi(e)) { LOG("guest clock: clock_gettime (DM_FAST_CLOCK=0)"); return; }
    if (detclock_cfg()) return;
    e = getenv("DM_TICK_NAP"); if (e && atoi(e) > 0) { LOG("guest clock: clock_gettime (DM_TICK_NAP counts the reads)"); return; }
    uint64_t hz = clk_hz(), c0, c1, t0, t1; struct timespec ts = {0, 5000000};
    clk_pair(&c0, &t0); nanosleep(&ts, 0); clk_pair(&c1, &t1);
    double rate = t1 > t0 ? (double)(c1 - c0) * 1e9 / (double)(t1 - t0) : 0;
    if (hz < 1000000 || rate < (double)hz * 0.995 || rate > (double)hz * 1.005) { LOG("guest clock: clock_gettime (the counter says %llu Hz and runs at %.0f)", (unsigned long long)hz, rate); return; }
    pthread_mutex_lock(&g_gfz_mu);
    g_clk_hz = hz; dm_gclk.whole = 1000000000u / hz; dm_gclk.frac = (uint64_t)(((unsigned __int128)(1000000000u % hz) << 64) / hz); dm_gclk.ss = clk_ss();
    int frozen = atomic_load(&g_gfz); clk_pair(&c1, &t1);
    uint64_t at = clk_of_ns(frozen ? atomic_load(&g_gfrozen) : t1 - atomic_load(&g_glag)), ok = c1 >= at && !((c1 - at) & CLK_OFF);
    if (ok) { g_clk_frozen = at; if (!frozen) atomic_store(&dm_gclk.lag, c1 - at); atomic_store(&g_clk_on, 1); }
    pthread_mutex_unlock(&g_gfz_mu);
    if (ok) LOG("guest clock: the CPU's counter, %llu Hz (measured %.0f)%s", (unsigned long long)hz, rate, dm_gclk.ss ? ", self-synchronized reads" : "");
    else LOG("guest clock: clock_gettime (the counter is behind CLOCK_MONOTONIC)");
#endif
}
// Entropy source: true random by default (arc4random); with DM_DETCLOCK on it becomes a fixed-seed splitmix64 stream (so that replay pictures are byte-for-byte comparable, the camp blue fire particles differed between two passes).
// The two outlets (libc getentropy, svc GetInfo RandomEntropy) share one stream; the call count is reported in the log (first call and every 1000 calls)
static _Atomic uint64_t g_detrng = 0x5357444554524e47ull; static _Atomic uint64_t g_detrng_n;
uint64_t dm_entropy64(void) {
    if (!detclock_cfg()) return ((uint64_t)arc4random() << 32) | arc4random();
    uint64_t z = atomic_fetch_add(&g_detrng, 0x9E3779B97F4A7C15ull) + 0x9E3779B97F4A7C15ull;
    z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull; z = (z ^ (z >> 27)) * 0x94D049BB133111EBull; z ^= z >> 31;
    uint64_t n = atomic_fetch_add(&g_detrng_n, 1) + 1; if (n == 1 || n % 1000 == 0) LOG("DM_DETCLOCK: deterministic entropy call %llu", (unsigned long long)n);
    return z;
}
HLE("getentropy", int, g_getentropy, void *p, size_t n) {
    if (!detclock_cfg()) { arc4random_buf(p, n); return 0; }
    for (size_t i = 0; i < n; i += 8) { uint64_t v = dm_entropy64(); memcpy((uint8_t *)p + i, &v, n - i < 8 ? n - i : 8); }
    return 0;
}
// The SDK's own getentropy (Unicorn Overlord, SDK 16.2.4: std::random_device at nnMain) fills through nn::crypto::GenerateCryptographicallyRandomBytes, which opens the csrng service;
// Pokémon Legends: Z-A (SDK 19) calls it first thing in nnMain (main+0x1734b4)
// (InitializeCsrng → sm::Initialize, the game aborted there). The call goes through the sdk's PLT, so the takeover gives it the same stream as getentropy above
HLE_FORCE("_ZN2nn6crypto36GenerateCryptographicallyRandomBytesEPvm", "csrng service; host entropy (the getentropy stream)", void, g_csrng_bytes, void *p, size_t n) {
    g_getentropy(p, n);
}

// ---------- getenv: the game profile's game_env ----------
// Horizon gives a program no environment, and the SDK's C library starts with an empty environ. Runtimes that take their settings from the environment then run on defaults sized for the
// Switch's 64 GB alias region: Absolum's .NET GC (NativeAOT) reserves 5 × its heap limit as its region range, 3.75 GB, unless DOTNET_GCRegionRange says otherwise.
// The profile's game_env (KEY=VALUE, separated by spaces; DM_GAME_ENV overrides it, also from Documents/env.txt) answers getenv for those names; any other name goes to the SDK's own getenv
static const char **g_env_kv;   // "KEY=VALUE" strings, NULL-terminated
static void game_env_init(void) {
    const char *e = getenv("DM_GAME_ENV"); if (!e) e = DM_GAME_ENV;
    int n = 0; for (const char *p = e; *p; p++) n += *p == '=';
    if (!(g_env_kv = calloc((size_t)n + 1, sizeof *g_env_kv))) die("game_env allocation failed");
    char *s = strdup(e); int k = 0;
    for (char *t = strtok(s, " "); t && k < n; t = strtok(NULL, " ")) if (strchr(t, '=')) g_env_kv[k++] = t;
    if (k) LOG("game environment (%s): %s", getenv("DM_GAME_ENV") ? "DM_GAME_ENV" : "game profile game_env", e);
}
static const char *const *game_env(void) { static pthread_once_t once = PTHREAD_ONCE_INIT; pthread_once(&once, game_env_init); return g_env_kv; }
HLE_FORCE("getenv", "the game profile's game_env answers its names; the SDK's own getenv (an empty environ on Horizon) the rest", char *, g_getenv, const char *name) {
    static char *(*orig)(const char *);
    size_t n = name ? strlen(name) : 0;
    for (const char *const *p = game_env(); n && *p; p++) if (!strncmp(*p, name, n) && (*p)[n] == '=') return (char *)*p + n + 1;
    if (!orig && !(orig = guest_sym("getenv"))) return NULL;
    return orig(name);
}

// ---------- nn::mem::StandardAllocator::Allocate(size): Vanillaware's large blocks aligned to 64 KB (profile key alloc_big_align) ----------
// 13 Sentinels 1.10's own malloc (main 4b632573…, main+0x310550) is StandardAllocator::Allocate(size). It gets the storage of a GPU memory pool from malloc rounded only to 4 KB (main+0x3073b8),
//   then cuts three ring heaps out of the pool at 64 KB alignment relative to the GPU address (main+0x30c118), and the pool size is exactly their sum (main+0x307adc). On the Switch a pool's GPU address is aligned to a big page;
//   the host's GPU address is the CPU address, which is only 4 KB aligned, so up to 60 KB is lost at the start, the third ring heap (16 MB, used by the main thread's allocations while a command buffer is recorded) does not fit and keeps base 0,
//   and the first allocation while recording writes through a null pointer (main+0x2fa9a0, when the prologue enters its first battle).
// Unicorn Overlord 1.05 (main c841ffe2…), the same engine: operator new (main+0x5a55d4) takes the calling thread's ring heap (bump allocator main+0x5b8504: cursor +0x20 starts at the base) and one kept base 0.
//   Past the title screen the first allocation from it returned 0, which operator new's null check skipped, and the next returned 0x200; its constructor (main+0x5a3224 via main+0x4c754) wrote to 0x268.
//   With the profile key, allocations of 64 KB or more are aligned to 64 KB (Allocate(size, 0x10000)), which puts the pool storage on a 64 KB boundary. Other games forward unchanged
static void *(*g_sa_alloc)(void *, size_t), *(*g_sa_alloc_al)(void *, size_t, size_t);
static int g_sa_big_align;
static pthread_once_t g_sa_once = PTHREAD_ONCE_INIT;
static void sa_init(void) {
    module_t *ms = NULL; for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "sdk")) ms = &g_mod[i];
    g_sa_alloc = ms ? module_sym(ms, "_ZN2nn3mem17StandardAllocator8AllocateEm") : NULL;
    g_sa_alloc_al = ms ? module_sym(ms, "_ZN2nn3mem17StandardAllocator8AllocateEmm") : NULL;
    if (!g_sa_alloc || !g_sa_alloc_al) die("StandardAllocator::Allocate not found in the SDK");
    g_sa_big_align = DM_GAME_ALLOC_BIG_ALIGN;
    if (g_sa_big_align) LOG("StandardAllocator::Allocate: allocations ≥ 64 KB are 64 KB aligned (game profile alloc_big_align: memory pool storage, see hle_os.c)");
}
HLE_FORCE("_ZN2nn3mem17StandardAllocator8AllocateEm", "passed straight to the SDK; with the profile's alloc_big_align (13 Sentinels, Unicorn Overlord) allocations ≥ 64 KB are 64 KB aligned (memory pool start)", void *, h_mem_SAAllocate, void *self, size_t size) {
    pthread_once(&g_sa_once, sa_init);
    return g_sa_big_align && size >= 0x10000 ? g_sa_alloc_al(self, size, 0x10000) : g_sa_alloc(self, size);
}

// Address regions the game's modules take (nn::os::AllocateAddressRegion / FreeAddressRegion, Unity 6's own memory): passed straight to the SDK and counted. A refused region is
// invisible to the host otherwise (the SDK's VammManager places regions in the alias region itself, and only the pages mapped into them reach MapPhysicalMemory): Graveyard Keeper 2's
// Unity allocator got no region about 24 minutes into play, returned null to the Boehm GC's memalign, and the GC aborted (main+0x6cd910) with nothing in the log naming the cause.
// One line per 256 MB crossed by the bytes reserved or by the highest region end, one red line per refusal (the first 8)
static Result (*g_ar_alloc)(uint64_t *, size_t), (*g_ar_free)(uint64_t);
static pthread_once_t g_ar_once = PTHREAD_ONCE_INIT;
static pthread_mutex_t g_ar_mu = PTHREAD_MUTEX_INITIALIZER;
static struct { uint64_t a, n; } *g_ar; static int g_nar, g_car; static uint64_t g_ar_bytes, g_ar_top;
static void ar_init(void) {
    module_t *ms = NULL; for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "sdk")) ms = &g_mod[i];
    g_ar_alloc = ms ? module_sym(ms, "_ZN2nn2os21AllocateAddressRegionEPmm") : NULL;
    g_ar_free = ms ? module_sym(ms, "_ZN2nn2os17FreeAddressRegionEm") : NULL;
    if (!g_ar_alloc || !g_ar_free) die("nn::os::AllocateAddressRegion / FreeAddressRegion not found in the SDK");
}
void svc_alias_range(uint8_t **base, size_t *size, uint64_t *mapped);   // hle_svc.c
static void ar_log(const char *what, size_t size, Result r) {   // caller holds g_ar_mu
    uint8_t *al; size_t ac; uint64_t mapped; svc_alias_range(&al, &ac, &mapped);
    LOG("%s[mem] %s +%#zx%s: %d address regions live, %.2f GB reserved, region ends up to +%.2f GB of the alias region (%.2f GB), %.2f GB mapped", r ? "[RED] " : "", what, size,
        r ? " refused" : "", g_nar, g_ar_bytes / 1073741824.0, g_ar_top / 1073741824.0, ac / 1073741824.0, mapped / 1073741824.0);
    if (r) LOG("[RED] [mem] AllocateAddressRegion result %#x (0x1803: no free range that large left in the alias region)", r);
}
HLE_FORCE("_ZN2nn2os21AllocateAddressRegionEPmm", "passed straight to the SDK; the regions are counted, and a refusal is logged", Result, h_os_AllocAR, uint64_t *out, size_t size) {
    pthread_once(&g_ar_once, ar_init);
    Result r = g_ar_alloc(out, size);
    pthread_mutex_lock(&g_ar_mu);
    if (r) { static int nred; if (nred++ < 8) ar_log("AllocateAddressRegion", size, r); }
    else {
        if (g_nar == g_car) { int c = g_car ? g_car * 2 : 256; void *nw = realloc(g_ar, (size_t)c * sizeof *g_ar); if (nw) { g_ar = nw; g_car = c; } }
        if (g_nar < g_car) { g_ar[g_nar].a = *out; g_ar[g_nar].n = size; g_nar++; g_ar_bytes += size; }
        uint8_t *al; size_t ac; uint64_t mapped; svc_alias_range(&al, &ac, &mapped);
        uint64_t t0 = g_ar_top, end = *out + size - (uint64_t)(uintptr_t)al;
        if (end > g_ar_top && end <= ac) g_ar_top = end;
        if ((g_ar_bytes - size) >> 28 != g_ar_bytes >> 28 || t0 >> 28 != g_ar_top >> 28) ar_log("AllocateAddressRegion", size, 0);
    }
    pthread_mutex_unlock(&g_ar_mu);
    return r;
}
// StandardAllocator over more address space than the alias region holds: with virtual address memory a game may initialize its allocator over what the Switch's 64 GB alias region
// allows (Pokémon Legends: Arceus 1.1.1: Initialize(nullptr, 32 GB) from nninitStartup, main+0x2779d8c; the SDK's AllocateAddressRegion refused it and nninitStartup reached Break at
// sdk+0x39fb54). With a null address and a size that does not fit, the size becomes what the alias region has room for: less the regions made so far, the SDK's 62 MB node area (the
// node-area cut, sdk_patches.py) and 256 MB for the regions made after it, in 32 MB steps (upstream's host rule, "StandardAllocators over 12 to 62 GB of address space"). The SDK lays out
// the region and its CentralHeap from that size, and the pool, not the region, bounds what the heap maps. A request that fits is passed as it is
static void (*g_sa_init)(void *, void *, size_t), (*g_sa_init_b)(void *, void *, size_t, bool);
static pthread_once_t g_sa_init_once = PTHREAD_ONCE_INIT;
static void sa_init_find(void) {
    module_t *ms = NULL; for (int i = 0; i < g_nmod; i++) if (!strcmp(g_mod[i].name, "sdk")) ms = &g_mod[i];
    g_sa_init = ms ? module_sym(ms, "_ZN2nn3mem17StandardAllocator10InitializeEPvm") : NULL;
    g_sa_init_b = ms ? module_sym(ms, "_ZN2nn3mem17StandardAllocator10InitializeEPvmb") : NULL;
}
static size_t sa_cap(void *addr, size_t size) {
    if (addr) return size;
    uint8_t *al; size_t ac; uint64_t mapped; svc_alias_range(&al, &ac, &mapped);
    pthread_mutex_lock(&g_ar_mu); uint64_t used = g_ar_bytes; pthread_mutex_unlock(&g_ar_mu);
    uint64_t keep = used + 0x3e00000 + 0x10000000, room = ac > keep ? (ac - keep) & ~(uint64_t)0x1ffffff : 0;
    if (size <= room || !room) return size;
    LOG("[mem] StandardAllocator::Initialize(nullptr, %.2f GB): %.2f GB of address space, what the alias region (%.2f GB) has room for", size / 1073741824.0, room / 1073741824.0, ac / 1073741824.0);
    return (size_t)room;
}
HLE_FORCE("_ZN2nn3mem17StandardAllocator10InitializeEPvm", "passed to the SDK; with virtual address memory, a size the alias region has no room for is lowered to the room there is", void, h_mem_SAInit, void *self, void *addr, size_t size) {
    pthread_once(&g_sa_init_once, sa_init_find);
    if (!g_sa_init) die("StandardAllocator::Initialize(void *, size_t) not found in the SDK");
    g_sa_init(self, addr, sa_cap(addr, size));
}
HLE_FORCE("_ZN2nn3mem17StandardAllocator10InitializeEPvmb", "passed to the SDK; with virtual address memory, a size the alias region has no room for is lowered to the room there is", void, h_mem_SAInitB, void *self, void *addr, size_t size, bool cache) {
    pthread_once(&g_sa_init_once, sa_init_find);
    if (!g_sa_init_b) die("StandardAllocator::Initialize(void *, size_t, bool) not found in the SDK");
    g_sa_init_b(self, addr, sa_cap(addr, size), cache);
}
HLE_FORCE("_ZN2nn2os17FreeAddressRegionEm", "passed straight to the SDK; the regions are counted", Result, h_os_FreeAR, uint64_t addr) {
    pthread_once(&g_ar_once, ar_init);
    Result r = g_ar_free(addr);
    pthread_mutex_lock(&g_ar_mu);
    for (int i = 0; i < g_nar; i++) if (g_ar[i].a == addr) {
        uint64_t b0 = g_ar_bytes, n = g_ar[i].n; g_ar_bytes -= n; g_ar[i] = g_ar[--g_nar];
        if (b0 >> 28 != g_ar_bytes >> 28) ar_log("FreeAddressRegion", (size_t)n, 0);
        break;
    }
    pthread_mutex_unlock(&g_ar_mu);
    return r;
}
