/* Generic open-addressing hash table over opaque key/value blobs.
 *
 * Unlike magic_map.c (which hardcodes int/str key and value kinds), this table
 * knows nothing about the types it stores: the caller supplies the blob sizes
 * plus a hash and an equality function pointer. Magic's monomorphizer emits one
 * `__ghash_<K>` / `__geq_<K>` thunk pair per instantiation of `HashMap[K, V]`
 * or `Set[T]`, so an arbitrary key type works as long as it implements the
 * built-in `Hash` and `Eq` traits.
 *
 * The one thing the table does need to know about is heap-owned C strings: a
 * `str` key or value is an 8-byte `char*` blob whose pointee must be copied on
 * insert and released on overwrite/remove/free, otherwise the table would alias
 * a Magic string whose lifetime it does not control. That is what the
 * `key_kind` / `val_kind` slot kinds select.
 */

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define MAGIC_GSLOT_PLAIN 0
#define MAGIC_GSLOT_STR 1

#define MAGIC_GMAP_EMPTY 0
#define MAGIC_GMAP_OCCUPIED 1
#define MAGIC_GMAP_TOMB 2

#define MAGIC_GMAP_MIN_CAPACITY 8
#define MAGIC_GMAP_MAGIC 0x476D6170u /* 'Gmap' */

typedef int64_t (*MagicGHashFn)(const void*);
typedef int32_t (*MagicGEqFn)(const void*, const void*);

typedef struct {
    uint32_t tag;
    int32_t key_size;
    int32_t val_size;
    int32_t key_kind;
    int32_t val_kind;
    MagicGHashFn hash_fn;
    MagicGEqFn eq_fn;
    unsigned char* keys;
    unsigned char* vals;
    unsigned char* states;
    int32_t capacity;
    int32_t size;
    int32_t tombs;
} MagicGMap;

static MagicGMap* magic_gmap_ptr(int64_t handle) {
    MagicGMap* map;
    if (handle == 0) {
        return NULL;
    }
    map = (MagicGMap*)(uintptr_t)handle;
    if (map->tag != MAGIC_GMAP_MAGIC) {
        return NULL;
    }
    return map;
}

static char* magic_gmap_strdup(const char* s) {
    size_t n;
    char* copy;
    if (s == NULL) {
        s = "";
    }
    n = strlen(s);
    copy = (char*)malloc(n + 1);
    if (copy == NULL) {
        return NULL;
    }
    memcpy(copy, s, n + 1);
    return copy;
}

static unsigned char* magic_gmap_key_slot(MagicGMap* map, int32_t slot) {
    return map->keys + (size_t)slot * (size_t)map->key_size;
}

static unsigned char* magic_gmap_val_slot(MagicGMap* map, int32_t slot) {
    if (map->val_size == 0) {
        return NULL;
    }
    return map->vals + (size_t)slot * (size_t)map->val_size;
}

static void magic_gmap_release_str(int32_t kind, unsigned char* blob) {
    char* owned;
    if (kind != MAGIC_GSLOT_STR || blob == NULL) {
        return;
    }
    memcpy(&owned, blob, sizeof(char*));
    free(owned);
    owned = NULL;
    memcpy(blob, &owned, sizeof(char*));
}

/* Store `src` into `dst`, taking a private copy when the slot owns a string. */
static int magic_gmap_store(int32_t kind, int32_t size, unsigned char* dst, const void* src) {
    const char* incoming;
    char* copy;
    if (size == 0 || dst == NULL) {
        return 1;
    }
    if (src == NULL) {
        memset(dst, 0, (size_t)size);
        return 1;
    }
    if (kind == MAGIC_GSLOT_STR) {
        memcpy(&incoming, src, sizeof(const char*));
        copy = magic_gmap_strdup(incoming);
        if (copy == NULL) {
            return 0;
        }
        memcpy(dst, &copy, sizeof(char*));
        return 1;
    }
    memcpy(dst, src, (size_t)size);
    return 1;
}

/* Hand a stored blob back to the caller; string slots hand back a fresh copy so
 * the caller owns what it frees. */
static int magic_gmap_load(int32_t kind, int32_t size, void* dst, const unsigned char* src) {
    const char* stored;
    char* copy;
    if (size == 0 || dst == NULL) {
        return 1;
    }
    if (kind == MAGIC_GSLOT_STR) {
        memcpy(&stored, src, sizeof(const char*));
        copy = magic_gmap_strdup(stored);
        if (copy == NULL) {
            return 0;
        }
        memcpy(dst, &copy, sizeof(char*));
        return 1;
    }
    memcpy(dst, src, (size_t)size);
    return 1;
}

static int32_t magic_gmap_bucket(MagicGMap* map, const void* key) {
    int64_t hash = map->hash_fn(key);
    uint64_t mixed = (uint64_t)hash;
    /* The user hash may be low-entropy in its high bits (a small integer key
     * hashes to itself), so mix before masking with capacity-1. */
    mixed ^= mixed >> 33;
    mixed *= 0xff51afd7ed558ccdULL;
    mixed ^= mixed >> 33;
    return (int32_t)(mixed & (uint64_t)(map->capacity - 1));
}

/* Return the slot holding `key`, or -1. */
static int32_t magic_gmap_find(MagicGMap* map, const void* key) {
    int32_t index;
    int32_t probe;
    if (map->capacity == 0) {
        return -1;
    }
    index = magic_gmap_bucket(map, key);
    for (probe = 0; probe < map->capacity; probe++) {
        int32_t slot = (index + probe) & (map->capacity - 1);
        if (map->states[slot] == MAGIC_GMAP_EMPTY) {
            return -1;
        }
        if (map->states[slot] == MAGIC_GMAP_OCCUPIED
            && map->eq_fn(magic_gmap_key_slot(map, slot), key) != 0) {
            return slot;
        }
    }
    return -1;
}

/* Return the slot to write `key` into: its existing slot, else the first
 * reusable one. -1 only when the table is full, which the growth policy avoids. */
static int32_t magic_gmap_find_insert(MagicGMap* map, const void* key) {
    int32_t index;
    int32_t probe;
    int32_t first_reusable = -1;
    if (map->capacity == 0) {
        return -1;
    }
    index = magic_gmap_bucket(map, key);
    for (probe = 0; probe < map->capacity; probe++) {
        int32_t slot = (index + probe) & (map->capacity - 1);
        if (map->states[slot] == MAGIC_GMAP_EMPTY) {
            return first_reusable >= 0 ? first_reusable : slot;
        }
        if (map->states[slot] == MAGIC_GMAP_TOMB) {
            if (first_reusable < 0) {
                first_reusable = slot;
            }
            continue;
        }
        if (map->eq_fn(magic_gmap_key_slot(map, slot), key) != 0) {
            return slot;
        }
    }
    return first_reusable;
}

static int magic_gmap_rehash(MagicGMap* map, int32_t capacity) {
    unsigned char* keys;
    unsigned char* vals = NULL;
    unsigned char* states;
    int32_t old_capacity = map->capacity;
    unsigned char* old_keys = map->keys;
    unsigned char* old_vals = map->vals;
    unsigned char* old_states = map->states;
    int32_t slot;

    keys = (unsigned char*)calloc((size_t)capacity, (size_t)map->key_size);
    if (keys == NULL) {
        return 0;
    }
    if (map->val_size > 0) {
        vals = (unsigned char*)calloc((size_t)capacity, (size_t)map->val_size);
        if (vals == NULL) {
            free(keys);
            return 0;
        }
    }
    states = (unsigned char*)calloc((size_t)capacity, 1);
    if (states == NULL) {
        free(keys);
        free(vals);
        return 0;
    }

    map->keys = keys;
    map->vals = vals;
    map->states = states;
    map->capacity = capacity;
    map->size = 0;
    map->tombs = 0;

    for (slot = 0; slot < old_capacity; slot++) {
        unsigned char* old_key;
        int32_t target;
        if (old_states[slot] != MAGIC_GMAP_OCCUPIED) {
            continue;
        }
        old_key = old_keys + (size_t)slot * (size_t)map->key_size;
        target = magic_gmap_find_insert(map, old_key);
        if (target < 0) {
            continue;
        }
        /* Move the existing blobs verbatim: rehashing must not duplicate or
         * release the owned string a slot already holds. */
        memcpy(magic_gmap_key_slot(map, target), old_key, (size_t)map->key_size);
        if (map->val_size > 0) {
            memcpy(
                magic_gmap_val_slot(map, target),
                old_vals + (size_t)slot * (size_t)map->val_size,
                (size_t)map->val_size);
        }
        map->states[target] = MAGIC_GMAP_OCCUPIED;
        map->size++;
    }

    free(old_keys);
    free(old_vals);
    free(old_states);
    return 1;
}

int64_t __gmap_new(
    int32_t key_size,
    int32_t val_size,
    int32_t key_kind,
    int32_t val_kind,
    void* hash_fn,
    void* eq_fn) {
    MagicGMap* map;
    if (key_size <= 0 || hash_fn == NULL || eq_fn == NULL) {
        return 0;
    }
    if (val_size < 0) {
        val_size = 0;
    }
    map = (MagicGMap*)calloc(1, sizeof(MagicGMap));
    if (map == NULL) {
        return 0;
    }
    map->tag = MAGIC_GMAP_MAGIC;
    map->key_size = key_size;
    map->val_size = val_size;
    map->key_kind = key_kind;
    map->val_kind = val_kind;
    map->hash_fn = (MagicGHashFn)hash_fn;
    map->eq_fn = (MagicGEqFn)eq_fn;
    if (!magic_gmap_rehash(map, MAGIC_GMAP_MIN_CAPACITY)) {
        free(map);
        return 0;
    }
    return (int64_t)(uintptr_t)map;
}

int64_t __gmap_len(int64_t handle) {
    MagicGMap* map = magic_gmap_ptr(handle);
    if (map == NULL) {
        return 0;
    }
    return (int64_t)map->size;
}

int32_t __gmap_set(int64_t handle, const void* key, const void* val) {
    MagicGMap* map = magic_gmap_ptr(handle);
    int32_t slot;
    if (map == NULL || key == NULL) {
        return 0;
    }
    if ((map->size + map->tombs) * 2 >= map->capacity) {
        int32_t next = map->size * 2 >= map->capacity ? map->capacity * 2 : map->capacity;
        if (!magic_gmap_rehash(map, next < MAGIC_GMAP_MIN_CAPACITY ? MAGIC_GMAP_MIN_CAPACITY : next)) {
            return 0;
        }
    }
    slot = magic_gmap_find_insert(map, key);
    if (slot < 0) {
        return 0;
    }
    if (map->states[slot] == MAGIC_GMAP_OCCUPIED) {
        /* Key already present: replace only the value, keeping the stored key
         * so its owned string is not churned. */
        if (map->val_size > 0) {
            magic_gmap_release_str(map->val_kind, magic_gmap_val_slot(map, slot));
            if (!magic_gmap_store(map->val_kind, map->val_size, magic_gmap_val_slot(map, slot), val)) {
                return 0;
            }
        }
        return 1;
    }
    if (map->states[slot] == MAGIC_GMAP_TOMB) {
        map->tombs--;
    }
    if (!magic_gmap_store(map->key_kind, map->key_size, magic_gmap_key_slot(map, slot), key)) {
        return 0;
    }
    if (map->val_size > 0
        && !magic_gmap_store(map->val_kind, map->val_size, magic_gmap_val_slot(map, slot), val)) {
        magic_gmap_release_str(map->key_kind, magic_gmap_key_slot(map, slot));
        return 0;
    }
    map->states[slot] = MAGIC_GMAP_OCCUPIED;
    map->size++;
    return 1;
}

int32_t __gmap_has(int64_t handle, const void* key) {
    MagicGMap* map = magic_gmap_ptr(handle);
    if (map == NULL || key == NULL) {
        return 0;
    }
    return magic_gmap_find(map, key) >= 0 ? 1 : 0;
}

int32_t __gmap_get(int64_t handle, const void* key, void* out_val) {
    MagicGMap* map = magic_gmap_ptr(handle);
    int32_t slot;
    if (map == NULL || key == NULL) {
        return 0;
    }
    slot = magic_gmap_find(map, key);
    if (slot < 0) {
        return 0;
    }
    if (map->val_size == 0) {
        return 1;
    }
    if (!magic_gmap_load(map->val_kind, map->val_size, out_val, magic_gmap_val_slot(map, slot))) {
        return 0;
    }
    return 1;
}

int32_t __gmap_remove(int64_t handle, const void* key) {
    MagicGMap* map = magic_gmap_ptr(handle);
    int32_t slot;
    if (map == NULL || key == NULL) {
        return 0;
    }
    slot = magic_gmap_find(map, key);
    if (slot < 0) {
        return 0;
    }
    magic_gmap_release_str(map->key_kind, magic_gmap_key_slot(map, slot));
    if (map->val_size > 0) {
        magic_gmap_release_str(map->val_kind, magic_gmap_val_slot(map, slot));
    }
    map->states[slot] = MAGIC_GMAP_TOMB;
    map->size--;
    map->tombs++;
    return 1;
}

/* Iterate occupied slots. `*cursor` starts at 0 and is advanced past the slot
 * that was yielded; returns 0 once the table is exhausted. */
int32_t __gmap_iter_next(int64_t handle, int64_t* cursor, void* out_key, void* out_val) {
    MagicGMap* map = magic_gmap_ptr(handle);
    int64_t index;
    if (map == NULL || cursor == NULL) {
        return 0;
    }
    for (index = *cursor; index < (int64_t)map->capacity; index++) {
        if (map->states[index] != MAGIC_GMAP_OCCUPIED) {
            continue;
        }
        *cursor = index + 1;
        if (out_key != NULL
            && !magic_gmap_load(
                map->key_kind, map->key_size, out_key, magic_gmap_key_slot(map, (int32_t)index))) {
            return 0;
        }
        if (map->val_size > 0 && out_val != NULL
            && !magic_gmap_load(
                map->val_kind, map->val_size, out_val, magic_gmap_val_slot(map, (int32_t)index))) {
            return 0;
        }
        return 1;
    }
    *cursor = (int64_t)map->capacity;
    return 0;
}

void __gmap_free(int64_t handle) {
    MagicGMap* map = magic_gmap_ptr(handle);
    int32_t slot;
    if (map == NULL) {
        return;
    }
    for (slot = 0; slot < map->capacity; slot++) {
        if (map->states[slot] != MAGIC_GMAP_OCCUPIED) {
            continue;
        }
        magic_gmap_release_str(map->key_kind, magic_gmap_key_slot(map, slot));
        if (map->val_size > 0) {
            magic_gmap_release_str(map->val_kind, magic_gmap_val_slot(map, slot));
        }
    }
    free(map->keys);
    free(map->vals);
    free(map->states);
    map->tag = 0;
    free(map);
}

/* Built-in Hash/Eq thunks for `str` keys. Codegen could emit these inline, but
 * every `HashMap[str, _]` needs them, so keeping one shared definition here
 * avoids a per-instantiation copy in every module. */
int64_t __gmap_hash_str_slot(const void* key) {
    const char* s;
    uint64_t hash = 1469598103934665603ULL; /* FNV-1a 64 */
    memcpy(&s, key, sizeof(const char*));
    if (s == NULL) {
        return 0;
    }
    while (*s != '\0') {
        hash ^= (uint64_t)(unsigned char)(*s++);
        hash *= 1099511628211ULL;
    }
    return (int64_t)hash;
}

int32_t __gmap_eq_str_slot(const void* a, const void* b) {
    const char* lhs;
    const char* rhs;
    memcpy(&lhs, a, sizeof(const char*));
    memcpy(&rhs, b, sizeof(const char*));
    if (lhs == rhs) {
        return 1;
    }
    if (lhs == NULL || rhs == NULL) {
        return 0;
    }
    return strcmp(lhs, rhs) == 0 ? 1 : 0;
}

int64_t __gmap_hash_word_slot(const void* key) {
    int64_t word;
    uint64_t hash;
    memcpy(&word, key, sizeof(int64_t));
    hash = (uint64_t)word;
    hash ^= hash >> 30;
    hash *= 0xbf58476d1ce4e5b9ULL;
    hash ^= hash >> 27;
    hash *= 0x94d049bb133111ebULL;
    hash ^= hash >> 31;
    return (int64_t)hash;
}

int32_t __gmap_eq_word_slot(const void* a, const void* b) {
    int64_t lhs;
    int64_t rhs;
    memcpy(&lhs, a, sizeof(int64_t));
    memcpy(&rhs, b, sizeof(int64_t));
    return lhs == rhs ? 1 : 0;
}
