#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int64_t __gmap_new(int32_t, int32_t, int32_t, int32_t, void*, void*);
int32_t __gmap_set(int64_t, const void*, const void*);
int32_t __gmap_has(int64_t, const void*);
int32_t __gmap_get(int64_t, const void*, void*);
int32_t __gmap_remove(int64_t, const void*);
int64_t __gmap_len(int64_t);
void __gmap_free(int64_t);
int32_t __gmap_iter_next(int64_t, int64_t*, void*, void*);
int64_t __gmap_hash_str_slot(const void*);
int32_t __gmap_eq_str_slot(const void*, const void*);
int64_t __gmap_hash_word_slot(const void*);
int32_t __gmap_eq_word_slot(const void*, const void*);

#define CHECK(cond) do { if (!(cond)) { printf("FAIL %d: %s\n", __LINE__, #cond); fails++; } } while (0)

int main(void) {
    int fails = 0;
    int i;
    int64_t m = __gmap_new(8, 8, 1, 0, (void*)__gmap_hash_str_slot, (void*)__gmap_eq_str_slot);
    const char* ka = "alpha";
    const char* kb = "beta";
    int64_t v;
    CHECK(m != 0);
    v = 1; CHECK(__gmap_set(m, &ka, &v) == 1);
    v = 2; CHECK(__gmap_set(m, &kb, &v) == 1);
    v = 9; CHECK(__gmap_set(m, &ka, &v) == 1);
    CHECK(__gmap_len(m) == 2);
    v = 0; CHECK(__gmap_get(m, &ka, &v) == 1); CHECK(v == 9);
    CHECK(__gmap_has(m, &kb) == 1);
    CHECK(__gmap_remove(m, &kb) == 1);
    CHECK(__gmap_len(m) == 1);
    CHECK(__gmap_has(m, &kb) == 0);
    /* key copies must be independent of the caller buffer */
    {
        char buf[8];
        const char* kp = buf;
        int64_t got = 0;
        strcpy(buf, "mut");
        v = 77;
        CHECK(__gmap_set(m, &kp, &v) == 1);
        strcpy(buf, "xxx");
        kp = "mut";
        CHECK(__gmap_get(m, &kp, &got) == 1);
        CHECK(got == 77);
    }
    __gmap_free(m);

    /* str -> str, owned both sides */
    m = __gmap_new(8, 8, 1, 1, (void*)__gmap_hash_str_slot, (void*)__gmap_eq_str_slot);
    {
        const char* k = "k";
        char* val = malloc(8);
        char* out = NULL;
        strcpy(val, "v1");
        CHECK(__gmap_set(m, &k, &val) == 1);
        free(val);
        CHECK(__gmap_get(m, &k, &out) == 1);
        CHECK(out != NULL && strcmp(out, "v1") == 0);
        free(out);
    }
    __gmap_free(m);

    /* word keys, growth, tombstone reuse */
    m = __gmap_new(8, 8, 0, 0, (void*)__gmap_hash_word_slot, (void*)__gmap_eq_word_slot);
    for (i = 0; i < 500; i++) {
        int64_t k = i;
        int64_t val = i * 3;
        CHECK(__gmap_set(m, &k, &val) == 1);
    }
    CHECK(__gmap_len(m) == 500);
    for (i = 0; i < 500; i++) {
        int64_t k = i;
        int64_t got = -1;
        CHECK(__gmap_get(m, &k, &got) == 1);
        if (got != i * 3) { printf("FAIL value %d -> %lld\n", i, (long long)got); fails++; break; }
    }
    for (i = 0; i < 500; i += 2) {
        int64_t k = i;
        CHECK(__gmap_remove(m, &k) == 1);
    }
    CHECK(__gmap_len(m) == 250);
    for (i = 0; i < 500; i += 2) {
        int64_t k = i;
        int64_t val = 1;
        CHECK(__gmap_set(m, &k, &val) == 1);
    }
    CHECK(__gmap_len(m) == 500);
    {
        int64_t cursor = 0;
        int64_t k, val;
        int count = 0;
        while (__gmap_iter_next(m, &cursor, &k, &val) == 1) {
            count++;
        }
        CHECK(count == 500);
    }
    __gmap_free(m);

    /* set: val_size 0 */
    m = __gmap_new(8, 0, 1, 0, (void*)__gmap_hash_str_slot, (void*)__gmap_eq_str_slot);
    {
        const char* a = "x";
        const char* b = "y";
        CHECK(__gmap_set(m, &a, NULL) == 1);
        CHECK(__gmap_set(m, &b, NULL) == 1);
        CHECK(__gmap_set(m, &a, NULL) == 1);
        CHECK(__gmap_len(m) == 2);
        CHECK(__gmap_has(m, &b) == 1);
        CHECK(__gmap_remove(m, &a) == 1);
        CHECK(__gmap_len(m) == 1);
    }
    __gmap_free(m);

    printf(fails == 0 ? "GMAP OK\n" : "GMAP FAILURES: %d\n", fails);
    return fails == 0 ? 0 : 1;
}
