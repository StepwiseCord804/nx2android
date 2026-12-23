// The game's atomic loops as single LSE instructions (DM_LSE; Android). Switch games are built for the Cortex-A57 (ARMv8.0), so every atomic is a load-exclusive / store-exclusive
// loop: when another core takes the cache line between the two, the store fails and the loop starts again. A CPU with LSE (ARMv8.1; the Cortex-A55 / A75 and later) does the
// whole step in one instruction that cannot fail. Published times (linux-arm-kernel, "Overhead of arm64 LSE per-CPU atomics?", November 2025, fetch-add in a loop): alone 5.7 ns as a
// loop, 4.3 ns as LDADD (Neoverse V2); with one other core hammering the same word 164 ns and 12.5 ns (medians). Not measured on a phone here: DM_LSE is off by default.
// A loop is replaced in its own words, before the code is sealed: no detour, no longer than before, and nothing to port again. Every register, the flags, the memory and the order
// come out as after the loop's last pass:
//   ld(a)xr old,[b]; <op> new,old,m; st(l)xr st,new,[b]; cbnz st,<retry>        → ld<op>(a)(l) m,old,[b]; <op> new,old,m; mov st,#0; nop   (st holds m where m is a constant or inverted)
//   ld(a)xr old,[b]; st(l)xr st,new,[b]; cbnz st,<retry>                        → swp(a)(l) new,old,[b]; mov st,#0; nop
//   ld(a)xr old,[b]; cmp old,e; b.ne <out>; st(l)xr st,new,[b]; cbnz st,<retry> → mov old,e; cas(a)(l) old,new,[b]; cmp old,e; b.ne <out>; mov st,#0
//   ld(a)xr old,[b]; cbnz old,<out>; st(l)xr st,new,[b]; cbnz st,<retry>        → mov old,#0; cas(a)(l) old,new,[b]; cbnz old,<out>; mov st,#0
// The acquire (a) and release (l) are the loop's own; an LSE atomic with both orders at least as much as the pair. A loop with anything else in it stays, and so does one with a
// direct branch from elsewhere into its middle (an out-of-line retry block, patch_nso.py retry_block). A computed jump cannot land there: the store needs the loop's own load
// before it. Loops that stay may use the same words: a store by either kind clears the other cores' exclusive monitors, so mixing them is safe
#pragma once
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint32_t *w; size_t n; } lse_code;   // a run of instructions
typedef struct { unsigned add, bits, swap, cas, inside, all; } lse_count;   // replaced, by kind; left for a branch into the loop; load-exclusives seen

#define LSE_ZERO(rd) (0x52800000u | (rd))   // mov wN, #0
// ~imm of a logical immediate (N:immr:imms, bits 10-22), which is always one too: a run of k ones in an element of e bits, rotated right by r → e-k ones, rotated by r-k
static uint32_t lse_not_imm(uint32_t w) {
    unsigned n = w >> 22 & 1, r = w >> 16 & 63, s = w >> 10 & 63, e = 64;
    if (!n) for (e = 32; e > 2 && (s & e); e >>= 1) {}
    unsigned k = (s & (e - 1)) + 1; s = (s & ~(e - 1)) | (e - k - 1); r = (r - k) & (e - 1);
    return n << 22 | r << 16 | (s & 63) << 10;
}
// The loop at w (n words from it on, back words before it) → its length and the words that replace it, or 0. level 2: compare-exchange too. kind: 0 add, 1 bits, 2 swap, 3 compare-exchange
static unsigned lse_form(const uint32_t *w, size_t n, size_t back, int level, uint32_t *out, int *kind) {
    uint32_t ld = w[0]; if ((ld & 0x3FFF7C00) != 0x085F7C00 || n < 3) return 0;   // ld(a)xr / b / h
    unsigned sz = ld >> 30, b = ld >> 5 & 31, old = ld & 31, A = ld >> 15 & 1, k = (w[1] & 0x3FE07C00) == 0x08007C00 ? 1 : (w[2] & 0x3FE07C00) == 0x08007C00 ? 2 : 3;
    if (n < k + 2) return 0;
    uint32_t sx = w[k], end = w[k + 1], x = w[1];
    unsigned st = sx >> 16 & 31, new = sx & 31, L = sx >> 15 & 1;
    if ((sx & 0x3FE07C00) != 0x08007C00 || sx >> 30 != sz || (sx >> 5 & 31) != b || st == 31 || st == b || st == new || old == 31 || old == b) return 0;
    if (b == 18 || old == 18 || st == 18 || new == 18) return 0;   // (the guest's x18 is never the machine's: data, not code)
    int retry = (end & 0xFF00001F) == (0x35000000 | st);           // cbnz wSt: never taken once the store cannot fail, wherever it goes
    uint32_t at = b << 5, al = A << 23 | L << 22;
    if (k == 1) {
        if (!retry || new == old) return 0;
        out[0] = sz << 30 | 0x38208000 | al | new << 16 | at | old; out[1] = LSE_ZERO(st); out[2] = 0xD503201F; *kind = 2; return 3;
    }
    unsigned sf = x >> 31, rn = x >> 5 & 31, rd = x & 31, rm = x >> 16 & 31;
    if (k == 2 && (x & 0x7F000000) == 0x35000000) {   // cbnz old,<out>: compare-exchange from 0
        int32_t to = (int32_t)(x << 8) >> 13;         // in words from the cbnz
        if (level < 2 || !retry || rd != old || new == old || (sz == 3 && !sf) || (to >= -17 && to <= -1) || to == -0x40000) return 0;
        out[0] = LSE_ZERO(old); out[1] = sz << 30 | 0x08A07C00 | A << 22 | L << 15 | old << 16 | at | new;
        out[2] = (x & 0xFF00001F) | ((uint32_t)(to - 1) & 0x7FFFF) << 5; out[3] = LSE_ZERO(st); *kind = 3; return 4;
    }
    if (k == 2) {
        if (!retry || rd != new || new == 31 || new == b || (sz == 3 && !sf)) return 0;
        uint32_t m = st, arg, op, lg = x >> 29 & 3;   // (a w or x operation on a narrower word: only its low bits are stored, and only they are read from m)
        if ((x & 0x1FC00000) == 0x11000000) {   // add / sub #imm (with or without the flags, as below: the operation itself stays)
            uint32_t i = x >> 10 & 0xFFF; if (rn != old || !i) return 0;
            arg = x >> 30 & 1 ? sf << 31 | 0x12800000 | (i - 1) << 5 | st : 0x52800000 | i << 5 | st; op = 0; *kind = 0;
        } else if ((x & 0x1F800000) == 0x12000000) {   // and / orr / eor #imm
            if (rn != old || (!sf && x >> 22 & 1)) return 0;
            arg = sf << 31 | 0x320003E0 | (lg % 3 ? x & 0x7FFC00 : lse_not_imm(x)) | st; op = lg % 3 == 0 ? 1 : lg == 1 ? 3 : 2; *kind = 1;
        } else if ((x & 0x1FE0FC00) == 0x0B000000 || (x & 0x1FC0FC00) == 0x0A000000) {   // add / sub, and / orr / eor (bic: N) with a register, unshifted
            int logic = !(x & 0x01000000), sub = !logic && x >> 30 & 1, inv = logic && x >> 21 & 1;
            if (inv && lg % 3) return 0;   // orn / eon
            if (rn != old) { if (rm != old || sub || inv) return 0; rm = rn; }
            if (rm == 31 || rm == 18 || rm == old || rm == new || rm == st) return 0;
            *kind = logic;
            if (sub) { arg = sf << 31 | 0x4B0003E0 | rm << 16 | st; op = 0; }                      // neg st, m
            else if (logic && !(lg % 3) && !inv) { arg = sf << 31 | 0x2A2003E0 | rm << 16 | st; op = 1; }   // mvn st, m: ldclr clears the bits set in its operand
            else { m = rm; arg = 0; op = !logic ? 0 : inv ? 1 : lg == 1 ? 3 : 2; }
        } else return 0;
        unsigned o = 0; if (m == st) out[o++] = arg;
        out[o++] = sz << 30 | 0x38200000 | al | m << 16 | op << 12 | at | old; out[o++] = x; out[o++] = LSE_ZERO(st); if (o < 4) out[o] = 0xD503201F;
        return 4;
    }
    // cmp old,e; b.ne <out>. The end may also be cmp st,#0 (a weak compare-exchange turned into a bool): its flags for a store that worked are those of cmp old,e when equal
    uint32_t bc = w[2], mv; int32_t to = (int32_t)(bc << 8) >> 13;
    if (level < 2 || (!retry && end != (0x7100001F | st << 5)) || (bc & 0xFF00001F) != 0x54000001 || new == old || rn != old || rd != 31) return 0;
    if (to == -0x40000) return 0;
    if (to >= -18 && to <= -2) {   // a failed compare that goes straight back to the load. With another e on the way it is a retry of the game's own (a list's push), else a lock's
        int32_t q = to + 2; if ((size_t)-q > back || (x & 0x7FC00000) == 0x71000000) return 0;   // poll, which only reads as a loop and would take the line each time as a cas
        while (q < 0 && (w[q] & 31) != rm) q++;
        if (!q) return 0;
    }
    if ((x & 0x7FC00000) == 0x71000000) {   // cmp old,#imm
        uint32_t i = x >> 10 & 0xFFF; if ((sz == 3) != sf || (!sz && i > 0xFF)) return 0;
        mv = 0x52800000 | i << 5 | old;
    } else {
        if ((x & 0x7FE0FC00) == 0x6B000000 && sz >= 2 ? (sz == 3) != sf : 1) {   // cmp old,e; for a byte or halfword only with uxtb / uxth: the cas compares e's low bits alone
            if (sz > 1 || (x & 0xFFE0FC00) != (sz ? 0x6B202000u : 0x6B200000u)) return 0;
        }
        if (rm == 18 || rm == old) return 0;   // (e may be st, as clang does in a weak compare-exchange: st is written last)
        mv = (sz == 3 ? 0xAA0003E0 : 0x2A0003E0) | rm << 16 | old;
    }
    out[0] = mv; out[1] = sz << 30 | 0x08A07C00 | A << 22 | L << 15 | old << 16 | at | new; out[2] = x;
    out[3] = (bc & 0xFF00001F) | ((uint32_t)(to - 1) & 0x7FFFF) << 5; out[4] = LSE_ZERO(st); *kind = 3; return 5;
}
// Where a direct branch goes (b, bl, b.cond, cbz / cbnz, tbz / tbnz), in words from it; 0: no branch
static inline int32_t lse_branch(uint32_t w) {
    if ((w & 0x7C000000) == 0x14000000) return (int32_t)(w << 6) >> 6;
    if ((w & 0xFF000000) == 0x54000000 || (w & 0x7E000000) == 0x34000000) return (int32_t)(w << 8) >> 13;
    if ((w & 0x7E000000) == 0x36000000) return (int32_t)(w << 13) >> 18;
    return 0;
}
// Replaces the loops in the module's code (writable, not yet run by any thread): its text and its patch area, whose stubs branch into the text
static void lse_patch(const lse_code *c, int nc, int level, lse_count *st) {
    typedef struct { uint32_t *w, o[5]; unsigned n; int kind, in; } loop_t; loop_t *l = NULL; size_t nl = 0, cap = 0;
    memset(st, 0, sizeof *st); if (level < 1) return;
    uint32_t o[5]; int kind;
    for (int i = 0; i < nc; i++) for (size_t k = 0; k < c[i].n; k++) {
        if ((c[i].w[k] & 0x3FFF7C00) != 0x085F7C00) continue;
        st->all++; unsigned n = lse_form(c[i].w + k, c[i].n - k, k, level, o, &kind); if (!n) continue;
        if (nl == cap) { cap = cap ? 2 * cap : 1024; loop_t *q = realloc(l, cap * sizeof *l); if (!q) { free(l); return; } l = q; }
        l[nl] = (loop_t){.w = c[i].w + k, .n = n, .kind = kind}; memcpy(l[nl++].o, o, n * 4); k += n - 1;
    }
    if (!nl) { free(l); return; }
    // The words inside the loops, one bit each: every direct branch in the module is looked up
    uint64_t *in[4] = {0}; if (nc > 4) { free(l); return; }
    for (int i = 0; i < nc; i++) if (!(in[i] = calloc(c[i].n / 64 + 1, 8))) goto out;
    for (size_t j = 0; j < nl; j++) for (int i = 0; i < nc; i++) if (l[j].w >= c[i].w && l[j].w < c[i].w + c[i].n)
        for (unsigned q = 1; q < l[j].n; q++) { size_t k = (size_t)(l[j].w - c[i].w) + q; in[i][k / 64] |= 1ull << k % 64; }
    for (int i = 0; i < nc; i++) for (size_t k = 0; k < c[i].n; k++) {
        int32_t d = lse_branch(c[i].w[k]); if (!d) continue;
        uintptr_t t = (uintptr_t)(c[i].w + k) + (uintptr_t)((intptr_t)d * 4);
        for (int h = 0; h < nc; h++) {
            size_t q = (t - (uintptr_t)c[h].w) / 4; if (t < (uintptr_t)c[h].w || q >= c[h].n || !(in[h][q / 64] >> q % 64 & 1)) continue;
            for (size_t j = 0; j < nl; j++) if (t > (uintptr_t)l[j].w && t < (uintptr_t)(l[j].w + l[j].n)) { l[j].in = 1; break; }   // (rare: a search a hit)
        }
    }
    for (size_t j = 0; j < nl; j++) {
        if (l[j].in) { st->inside++; continue; }
        memcpy(l[j].w, l[j].o, l[j].n * 4); kind = l[j].kind;
        if (kind == 0) st->add++; else if (kind == 1) st->bits++; else if (kind == 2) st->swap++; else st->cas++;
    }
out:
    for (int i = 0; i < nc; i++) free(in[i]);
    free(l);
}
