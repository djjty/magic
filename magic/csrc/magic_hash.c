/*
 * Magic runtime: MD5 and SHA-256 digests (mini implementations, no OpenSSL).
 * Returns malloc()-allocated lowercase hex strings.
 */

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static char* hash_strdup_empty(void) {
    char* buf = (char*)malloc(1);
    if (buf != NULL) {
        buf[0] = '\0';
    }
    return buf;
}

static char* hash_bytes_to_hex(const uint8_t* digest, size_t digest_len) {
    static const char* hex = "0123456789abcdef";
    char* out;
    size_t i;
    out = (char*)malloc(digest_len * 2 + 1);
    if (out == NULL) {
        return NULL;
    }
    for (i = 0; i < digest_len; ++i) {
        out[i * 2] = hex[(digest[i] >> 4) & 0x0f];
        out[i * 2 + 1] = hex[digest[i] & 0x0f];
    }
    out[digest_len * 2] = '\0';
    return out;
}

/* ---- MD5 (Colin Plumb public domain, RFC 1321) ---- */

#define MD5_BLOCK_LENGTH 64
#define MD5_DIGEST_LENGTH 16

typedef struct {
    uint64_t count;
    uint32_t state[4];
    uint8_t buffer[MD5_BLOCK_LENGTH];
} MagicMd5Ctx;

#define PUT_64BIT_LE(cp, value)                     \
    do {                                            \
        (cp)[7] = (uint8_t)((value) >> 56);         \
        (cp)[6] = (uint8_t)((value) >> 48);         \
        (cp)[5] = (uint8_t)((value) >> 40);         \
        (cp)[4] = (uint8_t)((value) >> 32);         \
        (cp)[3] = (uint8_t)((value) >> 24);         \
        (cp)[2] = (uint8_t)((value) >> 16);         \
        (cp)[1] = (uint8_t)((value) >> 8);          \
        (cp)[0] = (uint8_t)((value));                \
    } while (0)

#define PUT_32BIT_LE(cp, value)                     \
    do {                                            \
        (cp)[3] = (uint8_t)((value) >> 24);         \
        (cp)[2] = (uint8_t)((value) >> 16);         \
        (cp)[1] = (uint8_t)((value) >> 8);          \
        (cp)[0] = (uint8_t)((value));               \
    } while (0)

#define F1(x, y, z) (z ^ (x & (y ^ z)))
#define F2(x, y, z) F1(z, x, y)
#define F3(x, y, z) (x ^ y ^ z)
#define F4(x, y, z) (y ^ (x | ~z))
#define MD5STEP(f, w, x, y, z, data, s) \
    (w += f(x, y, z) + data, w = (w << s) | (w >> (32 - s)), w += x)

static const uint8_t md5_padding[MD5_BLOCK_LENGTH] = {
    0x80, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
    0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0
};

static void md5_transform(uint32_t state[4], const uint8_t block[MD5_BLOCK_LENGTH]);

static void md5_init(MagicMd5Ctx* ctx) {
    ctx->count = 0;
    ctx->state[0] = 0x67452301;
    ctx->state[1] = 0xefcdab89;
    ctx->state[2] = 0x98badcfe;
    ctx->state[3] = 0x10325476;
}

static void md5_update(MagicMd5Ctx* ctx, const uint8_t* input, size_t len) {
    size_t have;
    size_t need;

    have = (size_t)((ctx->count >> 3) & (MD5_BLOCK_LENGTH - 1));
    need = MD5_BLOCK_LENGTH - have;
    ctx->count += (uint64_t)len << 3;

    if (len >= need) {
        if (have != 0) {
            memcpy(ctx->buffer + have, input, need);
            md5_transform(ctx->state, ctx->buffer);
            input += need;
            len -= need;
            have = 0;
        }
        while (len >= MD5_BLOCK_LENGTH) {
            md5_transform(ctx->state, input);
            input += MD5_BLOCK_LENGTH;
            len -= MD5_BLOCK_LENGTH;
        }
    }
    if (len != 0) {
        memcpy(ctx->buffer + have, input, len);
    }
}

static void md5_pad(MagicMd5Ctx* ctx) {
    uint8_t count[8];
    size_t padlen;

    PUT_64BIT_LE(count, ctx->count);
    padlen = MD5_BLOCK_LENGTH - ((ctx->count >> 3) & (MD5_BLOCK_LENGTH - 1));
    if (padlen < 1 + 8) {
        padlen += MD5_BLOCK_LENGTH;
    }
    md5_update(ctx, md5_padding, padlen - 8);
    md5_update(ctx, count, 8);
}

static void md5_final(MagicMd5Ctx* ctx, uint8_t digest[MD5_DIGEST_LENGTH]) {
    int i;
    md5_pad(ctx);
    for (i = 0; i < 4; i++) {
        PUT_32BIT_LE(digest + i * 4, ctx->state[i]);
    }
}

static void md5_transform(uint32_t state[4], const uint8_t block[MD5_BLOCK_LENGTH]) {
    uint32_t a, b, c, d, in[MD5_BLOCK_LENGTH / 4];

    memcpy(in, block, sizeof(in));
    a = state[0];
    b = state[1];
    c = state[2];
    d = state[3];

    MD5STEP(F1, a, b, c, d, in[0] + 0xd76aa478, 7);
    MD5STEP(F1, d, a, b, c, in[1] + 0xe8c7b756, 12);
    MD5STEP(F1, c, d, a, b, in[2] + 0x242070db, 17);
    MD5STEP(F1, b, c, d, a, in[3] + 0xc1bdceee, 22);
    MD5STEP(F1, a, b, c, d, in[4] + 0xf57c0faf, 7);
    MD5STEP(F1, d, a, b, c, in[5] + 0x4787c62a, 12);
    MD5STEP(F1, c, d, a, b, in[6] + 0xa8304613, 17);
    MD5STEP(F1, b, c, d, a, in[7] + 0xfd469501, 22);
    MD5STEP(F1, a, b, c, d, in[8] + 0x698098d8, 7);
    MD5STEP(F1, d, a, b, c, in[9] + 0x8b44f7af, 12);
    MD5STEP(F1, c, d, a, b, in[10] + 0xffff5bb1, 17);
    MD5STEP(F1, b, c, d, a, in[11] + 0x895cd7be, 22);
    MD5STEP(F1, a, b, c, d, in[12] + 0x6b901122, 7);
    MD5STEP(F1, d, a, b, c, in[13] + 0xfd987193, 12);
    MD5STEP(F1, c, d, a, b, in[14] + 0xa679438e, 17);
    MD5STEP(F1, b, c, d, a, in[15] + 0x49b40821, 22);

    MD5STEP(F2, a, b, c, d, in[1] + 0xf61e2562, 5);
    MD5STEP(F2, d, a, b, c, in[6] + 0xc040b340, 9);
    MD5STEP(F2, c, d, a, b, in[11] + 0x265e5a51, 14);
    MD5STEP(F2, b, c, d, a, in[0] + 0xe9b6c7aa, 20);
    MD5STEP(F2, a, b, c, d, in[5] + 0xd62f105d, 5);
    MD5STEP(F2, d, a, b, c, in[10] + 0x02441453, 9);
    MD5STEP(F2, c, d, a, b, in[15] + 0xd8a1e681, 14);
    MD5STEP(F2, b, c, d, a, in[4] + 0xe7d3fbc8, 20);
    MD5STEP(F2, a, b, c, d, in[9] + 0x21e1cde6, 5);
    MD5STEP(F2, d, a, b, c, in[14] + 0xc33707d6, 9);
    MD5STEP(F2, c, d, a, b, in[3] + 0xf4d50d87, 14);
    MD5STEP(F2, b, c, d, a, in[8] + 0x455a14ed, 20);
    MD5STEP(F2, a, b, c, d, in[13] + 0xa9e3e905, 5);
    MD5STEP(F2, d, a, b, c, in[2] + 0xfcefa3f8, 9);
    MD5STEP(F2, c, d, a, b, in[7] + 0x676f02d9, 14);
    MD5STEP(F2, b, c, d, a, in[12] + 0x8d2a4c8a, 20);

    MD5STEP(F3, a, b, c, d, in[5] + 0xfffa3942, 4);
    MD5STEP(F3, d, a, b, c, in[8] + 0x8771f681, 11);
    MD5STEP(F3, c, d, a, b, in[11] + 0x6d9d6122, 16);
    MD5STEP(F3, b, c, d, a, in[14] + 0xfde5380c, 23);
    MD5STEP(F3, a, b, c, d, in[1] + 0xa4beea44, 4);
    MD5STEP(F3, d, a, b, c, in[4] + 0x4bdecfa9, 11);
    MD5STEP(F3, c, d, a, b, in[7] + 0xf6bb4b60, 16);
    MD5STEP(F3, b, c, d, a, in[10] + 0xbebfbc70, 23);
    MD5STEP(F3, a, b, c, d, in[13] + 0x289b7ec6, 4);
    MD5STEP(F3, d, a, b, c, in[0] + 0xeaa127fa, 11);
    MD5STEP(F3, c, d, a, b, in[3] + 0xd4ef3085, 16);
    MD5STEP(F3, b, c, d, a, in[6] + 0x04881d05, 23);
    MD5STEP(F3, a, b, c, d, in[9] + 0xd9d4d039, 4);
    MD5STEP(F3, d, a, b, c, in[12] + 0xe6db99e5, 11);
    MD5STEP(F3, c, d, a, b, in[15] + 0x1fa27cf8, 16);
    MD5STEP(F3, b, c, d, a, in[2] + 0xc4ac5665, 23);

    MD5STEP(F4, a, b, c, d, in[0] + 0xf4292244, 6);
    MD5STEP(F4, d, a, b, c, in[7] + 0x432aff97, 10);
    MD5STEP(F4, c, d, a, b, in[14] + 0xab9423a7, 15);
    MD5STEP(F4, b, c, d, a, in[5] + 0xfc93a039, 21);
    MD5STEP(F4, a, b, c, d, in[12] + 0x655b59c3, 6);
    MD5STEP(F4, d, a, b, c, in[3] + 0x8f0ccc92, 10);
    MD5STEP(F4, c, d, a, b, in[10] + 0xffeff47d, 15);
    MD5STEP(F4, b, c, d, a, in[1] + 0x85845dd1, 21);
    MD5STEP(F4, a, b, c, d, in[8] + 0x6fa87e4f, 6);
    MD5STEP(F4, d, a, b, c, in[15] + 0xfe2ce6e0, 10);
    MD5STEP(F4, c, d, a, b, in[6] + 0xa3014314, 15);
    MD5STEP(F4, b, c, d, a, in[13] + 0x4e0811a1, 21);
    MD5STEP(F4, a, b, c, d, in[4] + 0xf7537e82, 6);
    MD5STEP(F4, d, a, b, c, in[11] + 0xbd3af235, 10);
    MD5STEP(F4, c, d, a, b, in[2] + 0x2ad7d2bb, 15);
    MD5STEP(F4, b, c, d, a, in[9] + 0xeb86d391, 21);

    state[0] += a;
    state[1] += b;
    state[2] += c;
    state[3] += d;
}

#undef MD5STEP
#undef F4
#undef F3
#undef F2
#undef F1
#undef PUT_32BIT_LE
#undef PUT_64BIT_LE

/* ---- SHA-256 (FIPS 180-4 subset) ---- */

typedef struct {
    uint8_t data[64];
    uint32_t datalen;
    uint64_t bitlen;
    uint32_t state[8];
} MagicSha256Ctx;

static const uint32_t sha256_k[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};

#define SHA256_ROTR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))
#define SHA256_CH(x, y, z) (((x) & (y)) ^ (~(x) & (z)))
#define SHA256_MAJ(x, y, z) (((x) & (y)) ^ ((x) & (z)) ^ ((y) & (z)))
#define SHA256_EP0(x) (SHA256_ROTR(x, 2) ^ SHA256_ROTR(x, 13) ^ SHA256_ROTR(x, 22))
#define SHA256_EP1(x) (SHA256_ROTR(x, 6) ^ SHA256_ROTR(x, 11) ^ SHA256_ROTR(x, 25))
#define SHA256_SIG0(x) (SHA256_ROTR(x, 7) ^ SHA256_ROTR(x, 18) ^ ((x) >> 3))
#define SHA256_SIG1(x) (SHA256_ROTR(x, 17) ^ SHA256_ROTR(x, 19) ^ ((x) >> 10))

static void sha256_transform(MagicSha256Ctx* ctx, const uint8_t data[64]) {
    uint32_t m[64];
    uint32_t a, b, c, d, e, f, g, h;
    size_t i;

    for (i = 0; i < 16; ++i) {
        m[i] = ((uint32_t)data[i * 4] << 24) | ((uint32_t)data[i * 4 + 1] << 16) |
               ((uint32_t)data[i * 4 + 2] << 8) | ((uint32_t)data[i * 4 + 3]);
    }
    for (; i < 64; ++i) {
        m[i] = SHA256_SIG1(m[i - 2]) + m[i - 7] + SHA256_SIG0(m[i - 15]) + m[i - 16];
    }

    a = ctx->state[0];
    b = ctx->state[1];
    c = ctx->state[2];
    d = ctx->state[3];
    e = ctx->state[4];
    f = ctx->state[5];
    g = ctx->state[6];
    h = ctx->state[7];

    for (i = 0; i < 64; ++i) {
        uint32_t t1 = h + SHA256_EP1(e) + SHA256_CH(e, f, g) + sha256_k[i] + m[i];
        uint32_t t2 = SHA256_EP0(a) + SHA256_MAJ(a, b, c);
        h = g;
        g = f;
        f = e;
        e = d + t1;
        d = c;
        c = b;
        b = a;
        a = t1 + t2;
    }

    ctx->state[0] += a;
    ctx->state[1] += b;
    ctx->state[2] += c;
    ctx->state[3] += d;
    ctx->state[4] += e;
    ctx->state[5] += f;
    ctx->state[6] += g;
    ctx->state[7] += h;
}

static void sha256_init(MagicSha256Ctx* ctx) {
    ctx->datalen = 0;
    ctx->bitlen = 0;
    ctx->state[0] = 0x6a09e667;
    ctx->state[1] = 0xbb67ae85;
    ctx->state[2] = 0x3c6ef372;
    ctx->state[3] = 0xa54ff53a;
    ctx->state[4] = 0x510e527f;
    ctx->state[5] = 0x9b05688c;
    ctx->state[6] = 0x1f83d9ab;
    ctx->state[7] = 0x5be0cd19;
}

static void sha256_update(MagicSha256Ctx* ctx, const uint8_t* data, size_t len) {
    size_t i;
    for (i = 0; i < len; ++i) {
        ctx->data[ctx->datalen] = data[i];
        ctx->datalen++;
        if (ctx->datalen == 64) {
            sha256_transform(ctx, ctx->data);
            ctx->bitlen += 512;
            ctx->datalen = 0;
        }
    }
}

static void sha256_final(MagicSha256Ctx* ctx, uint8_t hash[32]) {
    uint32_t i = ctx->datalen;
    size_t j;

    if (ctx->datalen < 56) {
        ctx->data[i++] = 0x80;
        while (i < 56) {
            ctx->data[i++] = 0x00;
        }
    } else {
        ctx->data[i++] = 0x80;
        while (i < 64) {
            ctx->data[i++] = 0x00;
        }
        sha256_transform(ctx, ctx->data);
        memset(ctx->data, 0, 56);
    }

    ctx->bitlen += (uint64_t)ctx->datalen * 8;
    ctx->data[63] = (uint8_t)(ctx->bitlen);
    ctx->data[62] = (uint8_t)(ctx->bitlen >> 8);
    ctx->data[61] = (uint8_t)(ctx->bitlen >> 16);
    ctx->data[60] = (uint8_t)(ctx->bitlen >> 24);
    ctx->data[59] = (uint8_t)(ctx->bitlen >> 32);
    ctx->data[58] = (uint8_t)(ctx->bitlen >> 40);
    ctx->data[57] = (uint8_t)(ctx->bitlen >> 48);
    ctx->data[56] = (uint8_t)(ctx->bitlen >> 56);
    sha256_transform(ctx, ctx->data);

    for (j = 0; j < 4; ++j) {
        hash[j] = (uint8_t)((ctx->state[0] >> (24 - j * 8)) & 0xff);
        hash[j + 4] = (uint8_t)((ctx->state[1] >> (24 - j * 8)) & 0xff);
        hash[j + 8] = (uint8_t)((ctx->state[2] >> (24 - j * 8)) & 0xff);
        hash[j + 12] = (uint8_t)((ctx->state[3] >> (24 - j * 8)) & 0xff);
        hash[j + 16] = (uint8_t)((ctx->state[4] >> (24 - j * 8)) & 0xff);
        hash[j + 20] = (uint8_t)((ctx->state[5] >> (24 - j * 8)) & 0xff);
        hash[j + 24] = (uint8_t)((ctx->state[6] >> (24 - j * 8)) & 0xff);
        hash[j + 28] = (uint8_t)((ctx->state[7] >> (24 - j * 8)) & 0xff);
    }
}

#undef SHA256_SIG1
#undef SHA256_SIG0
#undef SHA256_EP1
#undef SHA256_EP0
#undef SHA256_MAJ
#undef SHA256_CH
#undef SHA256_ROTR

char* __hash_md5(const char* data) {
    MagicMd5Ctx ctx;
    uint8_t digest[16];
    char* hex;
    if (data == NULL) {
        data = "";
    }
    md5_init(&ctx);
    md5_update(&ctx, (const uint8_t*)data, strlen(data));
    md5_final(&ctx, digest);
    hex = hash_bytes_to_hex(digest, 16);
    return hex != NULL ? hex : hash_strdup_empty();
}

char* __hash_sha256(const char* data) {
    MagicSha256Ctx ctx;
    uint8_t digest[32];
    char* hex;
    if (data == NULL) {
        data = "";
    }
    sha256_init(&ctx);
    sha256_update(&ctx, (const uint8_t*)data, strlen(data));
    sha256_final(&ctx, digest);
    hex = hash_bytes_to_hex(digest, 32);
    return hex != NULL ? hex : hash_strdup_empty();
}

/*
 * Streaming digests over an opaque int64 handle.
 *
 * Data is fed in a byte at a time and the digest is read back a byte at a time,
 * so no string crosses the FFI boundary in either direction: the intrinsic set
 * stays int-only and nothing needs freeing on the Magic side except the context
 * itself (__hash_ctx_free).
 *
 * Handles start well above the file/socket handle ranges so that the generic
 * `handle: int64` drop glue in codegen ignores them.
 */
#define MAGIC_HASH_CTX_BASE 1048576
#define MAGIC_HASH_MAX_CTX 64
#define MAGIC_HASH_KIND_MD5 0
#define MAGIC_HASH_KIND_SHA256 1

typedef struct {
    int used;
    int kind;
    int finished;
    int digest_len;
    MagicMd5Ctx md5;
    MagicSha256Ctx sha;
    uint8_t digest[32];
} MagicHashSlot;

static MagicHashSlot g_hash_slots[MAGIC_HASH_MAX_CTX];

static MagicHashSlot* magic_hash_slot(int64_t handle) {
    int64_t index = handle - MAGIC_HASH_CTX_BASE;
    if (index < 0 || index >= MAGIC_HASH_MAX_CTX) {
        return NULL;
    }
    if (!g_hash_slots[index].used) {
        return NULL;
    }
    return &g_hash_slots[index];
}

/* kind: 0 = MD5, 1 = SHA-256. Returns 0 when no slot is free. */
int64_t __hash_ctx_new(int kind) {
    int i;
    for (i = 0; i < MAGIC_HASH_MAX_CTX; i++) {
        if (g_hash_slots[i].used) {
            continue;
        }
        memset(&g_hash_slots[i], 0, sizeof(g_hash_slots[i]));
        g_hash_slots[i].used = 1;
        g_hash_slots[i].kind = (kind == MAGIC_HASH_KIND_SHA256)
            ? MAGIC_HASH_KIND_SHA256
            : MAGIC_HASH_KIND_MD5;
        if (g_hash_slots[i].kind == MAGIC_HASH_KIND_SHA256) {
            sha256_init(&g_hash_slots[i].sha);
            g_hash_slots[i].digest_len = 32;
        } else {
            md5_init(&g_hash_slots[i].md5);
            g_hash_slots[i].digest_len = 16;
        }
        return (int64_t)i + MAGIC_HASH_CTX_BASE;
    }
    return 0;
}

int __hash_ctx_update(int64_t handle, int value) {
    MagicHashSlot* slot = magic_hash_slot(handle);
    uint8_t byte_value;
    if (slot == NULL || slot->finished) {
        return -1;
    }
    byte_value = (uint8_t)(value & 0xff);
    if (slot->kind == MAGIC_HASH_KIND_SHA256) {
        sha256_update(&slot->sha, &byte_value, 1);
    } else {
        md5_update(&slot->md5, &byte_value, 1);
    }
    return 1;
}

/* Finalize; idempotent so digest bytes can be read repeatedly. */
int __hash_ctx_final(int64_t handle) {
    MagicHashSlot* slot = magic_hash_slot(handle);
    if (slot == NULL) {
        return -1;
    }
    if (slot->finished) {
        return slot->digest_len;
    }
    if (slot->kind == MAGIC_HASH_KIND_SHA256) {
        sha256_final(&slot->sha, slot->digest);
    } else {
        md5_final(&slot->md5, slot->digest);
    }
    slot->finished = 1;
    return slot->digest_len;
}

int __hash_ctx_digest_len(int64_t handle) {
    MagicHashSlot* slot = magic_hash_slot(handle);
    if (slot == NULL) {
        return 0;
    }
    return slot->digest_len;
}

int __hash_ctx_digest_byte(int64_t handle, int index) {
    MagicHashSlot* slot = magic_hash_slot(handle);
    if (slot == NULL || !slot->finished) {
        return 0;
    }
    if (index < 0 || index >= slot->digest_len) {
        return 0;
    }
    return (int)slot->digest[index];
}

int __hash_ctx_free(int64_t handle) {
    MagicHashSlot* slot = magic_hash_slot(handle);
    if (slot == NULL) {
        return 0;
    }
    memset(slot, 0, sizeof(*slot));
    return 1;
}
