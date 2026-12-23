// Android port: SHA-256 (FIPS 180-4) under CommonCrypto's names (dm/android/compat/include/CommonCrypto/CommonDigest.h), on the CPU's SHA-256 instructions where it has them.
// The game waits for it while it loads: every shader stage a game sets is hashed for its key (hle_nvn.c keys_hash), and every NRO it loads as a whole (hle_ro.c)
#include <CommonCrypto/CommonDigest.h>
#include <string.h>
#if defined(__aarch64__)
#include <arm_neon.h>
#if defined(__linux__)
#include <sys/auxv.h>
#endif
#endif

static const uint32_t K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
    0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
    0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
    0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
#define ROR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))

static void block(uint32_t s[8], const uint8_t *p) {
    uint32_t w[64], a, b, d, e, f, g, h, cc;
    for (int i = 0; i < 16; i++) w[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 | (uint32_t)p[4 * i + 2] << 8 | p[4 * i + 3];
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = ROR(w[i - 15], 7) ^ ROR(w[i - 15], 18) ^ (w[i - 15] >> 3), s1 = ROR(w[i - 2], 17) ^ ROR(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    a = s[0]; b = s[1]; cc = s[2]; d = s[3]; e = s[4]; f = s[5]; g = s[6]; h = s[7];
    for (int i = 0; i < 64; i++) {
        uint32_t t1 = h + (ROR(e, 6) ^ ROR(e, 11) ^ ROR(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i];
        uint32_t t2 = (ROR(a, 2) ^ ROR(a, 13) ^ ROR(a, 22)) + ((a & b) ^ (a & cc) ^ (b & cc));
        h = g; g = f; f = e; e = d + t1; d = cc; cc = b; b = a; a = t1 + t2;
    }
    s[0] += a; s[1] += b; s[2] += cc; s[3] += d; s[4] += e; s[5] += f; s[6] += g; s[7] += h;
}
static void blocks_c(uint32_t h[8], const uint8_t *p, size_t n) { for (; n; n--, p += 64) block(h, p); }
#if defined(__aarch64__)
#if defined(__clang__)
__attribute__((target("sha2")))
#else
__attribute__((target("+sha2")))
#endif
static void blocks_ce(uint32_t h[8], const uint8_t *p, size_t n) {   // ARMv8's SHA-256 instructions, four rounds a step, the schedule 16 rounds ahead
    uint32x4_t s0 = vld1q_u32(h), s1 = vld1q_u32(h + 4);
#define LOAD(i) vreinterpretq_u32_u8(vrev32q_u8(vld1q_u8(p + 16 * (i))))
#define ROUNDS(w, i) do { uint32x4_t k = vaddq_u32(w, vld1q_u32(K + 4 * (i))), t = s0; s0 = vsha256hq_u32(s0, s1, k); s1 = vsha256h2q_u32(s1, t, k); } while (0)
#define NEXT(a, b, c, d) a = vsha256su1q_u32(vsha256su0q_u32(a, b), c, d)
#define STEP4(i) ROUNDS(w0, i); NEXT(w0, w1, w2, w3); ROUNDS(w1, i + 1); NEXT(w1, w2, w3, w0); ROUNDS(w2, i + 2); NEXT(w2, w3, w0, w1); ROUNDS(w3, i + 3); NEXT(w3, w0, w1, w2)
    for (; n; n--, p += 64) {
        uint32x4_t a = s0, e = s1, w0 = LOAD(0), w1 = LOAD(1), w2 = LOAD(2), w3 = LOAD(3);
        STEP4(0); STEP4(4); STEP4(8); ROUNDS(w0, 12); ROUNDS(w1, 13); ROUNDS(w2, 14); ROUNDS(w3, 15);
        s0 = vaddq_u32(s0, a); s1 = vaddq_u32(s1, e);
    }
#undef LOAD
#undef ROUNDS
#undef NEXT
#undef STEP4
    vst1q_u32(h, s0); vst1q_u32(h + 4, s1);
}
static int has_ce(void) {
#if defined(__linux__)
    if (!(getauxval(AT_HWCAP) & (1ul << 6 /* HWCAP_SHA2 */))) return 0;
#endif
    uint8_t m[128]; uint32_t x[8] = {1, 2, 3, 4, 5, 6, 7, 8}, y[8]; memcpy(y, x, sizeof y);   // a wrong digest would lose every shader: checked once against the C rounds
    for (int i = 0; i < 128; i++) m[i] = (uint8_t)(i * 37 + 11);
    blocks_c(x, m, 2); blocks_ce(y, m, 2); return !memcmp(x, y, sizeof x);
}
static void blocks(uint32_t h[8], const uint8_t *p, size_t n) {
    static int ce = -1; int v = __atomic_load_n(&ce, __ATOMIC_RELAXED);
    if (v < 0) __atomic_store_n(&ce, v = has_ce(), __ATOMIC_RELAXED);
    (v ? blocks_ce : blocks_c)(h, p, n);
}
#else
#define blocks blocks_c
#endif
int CC_SHA256_Init(CC_SHA256_CTX *c) {
    static const uint32_t H0[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    memcpy(c->h, H0, sizeof H0); c->n = 0; c->used = 0; return 1;
}
int CC_SHA256_Update(CC_SHA256_CTX *c, const void *data, CC_LONG len) {
    const uint8_t *p = data; c->n += len;
    if (c->used) { unsigned k = 64 - c->used < len ? 64 - c->used : len; memcpy(c->buf + c->used, p, k); c->used += k; p += k; len -= k; if (c->used == 64) { blocks(c->h, c->buf, 1); c->used = 0; } }
    if (len >= 64) { blocks(c->h, p, len / 64); p += len & ~(CC_LONG)63; len &= 63; }
    if (len) { memcpy(c->buf, p, len); c->used = len; }
    return 1;
}
int CC_SHA256_Final(unsigned char *md, CC_SHA256_CTX *c) {
    uint64_t bits = c->n * 8; uint8_t pad = 0x80, z = 0;
    CC_SHA256_Update(c, &pad, 1);
    while (c->used != 56) CC_SHA256_Update(c, &z, 1);
    uint8_t lb[8]; for (int i = 0; i < 8; i++) lb[i] = (uint8_t)(bits >> (56 - 8 * i));
    CC_SHA256_Update(c, lb, 8);
    for (int i = 0; i < 8; i++) { md[4 * i] = (uint8_t)(c->h[i] >> 24); md[4 * i + 1] = (uint8_t)(c->h[i] >> 16); md[4 * i + 2] = (uint8_t)(c->h[i] >> 8); md[4 * i + 3] = (uint8_t)c->h[i]; }
    return 1;
}
unsigned char *CC_SHA256(const void *data, CC_LONG len, unsigned char *md) { CC_SHA256_CTX c; CC_SHA256_Init(&c); CC_SHA256_Update(&c, data, len); CC_SHA256_Final(md, &c); return md; }
