/* Open-addressing hash map and set for Magic runtime (int64 slots; str as pointers). */

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define MAGIC_KIND_INT 0
#define MAGIC_KIND_STR 1

#define MAP_EMPTY 0
#define MAP_OCCUPIED 1
#define MAP_TOMBSTONE 2

typedef struct {
    int32_t key_kind;
    int32_t val_kind;
    int32_t size;
    int32_t capacity;
    int64_t* keys;
    int64_t* vals;
    uint8_t* states;
} MagicMap;

typedef struct {
    int32_t elem_kind;
    int32_t size;
    int32_t capacity;
    int64_t* elems;
    uint8_t* states;
} MagicSet;

static int32_t magic_map_find_slot(MagicMap* map, int64_t key, int32_t for_insert);
static int32_t magic_set_find_slot(MagicSet* set, int64_t elem, int32_t for_insert);

static uint64_t fnv1a_u64(uint64_t h, uint64_t v) {
    h ^= v;
    h *= 1099511628211ULL;
    return h;
}

int64_t __hash_int(int64_t value) {
    uint64_t h = 14695981039346656037ULL;
    h = fnv1a_u64(h, (uint64_t)value);
    return (int64_t)h;
}

int64_t __hash_str(const char* s) {
    uint64_t h = 14695981039346656037ULL;
    if (s == NULL) {
        return (int64_t)h;
    }
    while (*s) {
        h = fnv1a_u64(h, (uint64_t)(unsigned char)(*s));
        s++;
    }
    return (int64_t)h;
}

static char* magic_strdup(const char* s) {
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

static int magic_key_equal(int32_t kind, int64_t a, int64_t b) {
    if (kind == MAGIC_KIND_INT) {
        return a == b;
    }
    if (a == b) {
        return 1;
    }
    if (a == 0 || b == 0) {
        return 0;
    }
    return strcmp((const char*)(uintptr_t)a, (const char*)(uintptr_t)b) == 0;
}

static uint64_t magic_key_hash(int32_t kind, int64_t key) {
    if (kind == MAGIC_KIND_INT) {
        return (uint64_t)__hash_int(key);
    }
    return (uint64_t)__hash_str((const char*)(uintptr_t)key);
}

static MagicMap* magic_map_ptr(int64_t handle) {
    if (handle == 0) {
        return NULL;
    }
    return (MagicMap*)(uintptr_t)handle;
}

static MagicSet* magic_set_ptr(int64_t handle) {
    if (handle == 0) {
        return NULL;
    }
    return (MagicSet*)(uintptr_t)handle;
}

static void magic_map_rehash(MagicMap* map, int32_t new_cap) {
    int64_t* old_keys = map->keys;
    int64_t* old_vals = map->vals;
    uint8_t* old_states = map->states;
    int32_t old_cap = map->capacity;
    int32_t i;

    map->capacity = new_cap;
    map->size = 0;
    map->keys = (int64_t*)calloc((size_t)new_cap, sizeof(int64_t));
    map->vals = (int64_t*)calloc((size_t)new_cap, sizeof(int64_t));
    map->states = (uint8_t*)calloc((size_t)new_cap, sizeof(uint8_t));
    if (map->keys == NULL || map->vals == NULL || map->states == NULL) {
        map->keys = old_keys;
        map->vals = old_vals;
        map->states = old_states;
        map->capacity = old_cap;
        return;
    }
    for (i = 0; i < old_cap; i++) {
        int32_t slot;
        if (old_states[i] != MAP_OCCUPIED) {
            continue;
        }
        slot = magic_map_find_slot(map, old_keys[i], 1);
        map->keys[slot] = old_keys[i];
        map->vals[slot] = old_vals[i];
        map->states[slot] = MAP_OCCUPIED;
        map->size++;
    }
    free(old_keys);
    free(old_vals);
    free(old_states);
}

static void magic_map_grow(MagicMap* map) {
    int32_t new_cap = map->capacity < 8 ? 8 : map->capacity * 2;
    magic_map_rehash(map, new_cap);
}

int64_t __map_new(int32_t key_kind, int32_t val_kind) {
    MagicMap* map = (MagicMap*)calloc(1, sizeof(MagicMap));
    if (map == NULL) {
        return 0;
    }
    map->key_kind = key_kind;
    map->val_kind = val_kind;
    map->capacity = 8;
    map->keys = (int64_t*)calloc(8, sizeof(int64_t));
    map->vals = (int64_t*)calloc(8, sizeof(int64_t));
    map->states = (uint8_t*)calloc(8, sizeof(uint8_t));
    if (map->keys == NULL || map->vals == NULL || map->states == NULL) {
        free(map->keys);
        free(map->vals);
        free(map->states);
        free(map);
        return 0;
    }
    return (int64_t)(uintptr_t)map;
}

void __map_free(int64_t handle) {
    MagicMap* map = magic_map_ptr(handle);
    int32_t i;
    if (map == NULL) {
        return;
    }
    for (i = 0; i < map->capacity; i++) {
        if (map->states[i] != MAP_OCCUPIED) {
            continue;
        }
        if (map->key_kind == MAGIC_KIND_STR && map->keys[i] != 0) {
            free((void*)(uintptr_t)map->keys[i]);
        }
        if (map->val_kind == MAGIC_KIND_STR && map->vals[i] != 0) {
            free((void*)(uintptr_t)map->vals[i]);
        }
    }
    free(map->keys);
    free(map->vals);
    free(map->states);
    free(map);
}

int32_t __map_len(int64_t handle) {
    MagicMap* map = magic_map_ptr(handle);
    if (map == NULL) {
        return 0;
    }
    return map->size;
}

static int32_t magic_map_find_slot(MagicMap* map, int64_t key, int32_t for_insert) {
    uint64_t hash = magic_key_hash(map->key_kind, key);
    int32_t mask = map->capacity - 1;
    int32_t idx = (int32_t)(hash & (uint64_t)mask);
    int32_t first_tomb = -1;
    int32_t probes = 0;
    while (probes < map->capacity) {
        if (map->states[idx] == MAP_EMPTY) {
            if (for_insert) {
                return first_tomb >= 0 ? first_tomb : idx;
            }
            return idx;
        }
        if (map->states[idx] == MAP_TOMBSTONE) {
            if (first_tomb < 0) {
                first_tomb = idx;
            }
        } else if (magic_key_equal(map->key_kind, map->keys[idx], key)) {
            return idx;
        }
        idx = (idx + 1) & mask;
        probes++;
    }
    if (for_insert) {
        return first_tomb >= 0 ? first_tomb : 0;
    }
    return -1;
}

int32_t __map_has(int64_t handle, int64_t key) {
    MagicMap* map = magic_map_ptr(handle);
    int32_t slot;
    if (map == NULL || map->capacity == 0) {
        return 0;
    }
    slot = magic_map_find_slot(map, key, 0);
    if (slot < 0) {
        return 0;
    }
    return map->states[slot] == MAP_OCCUPIED ? 1 : 0;
}

int64_t __map_get(int64_t handle, int64_t key, int64_t default_val) {
    MagicMap* map = magic_map_ptr(handle);
    int32_t slot;
    if (map == NULL || map->capacity == 0) {
        return default_val;
    }
    slot = magic_map_find_slot(map, key, 0);
    if (slot < 0 || map->states[slot] != MAP_OCCUPIED) {
        return default_val;
    }
    return map->vals[slot];
}

int32_t __map_get_int(int64_t handle, int64_t key, int32_t default_val) {
    return (int32_t)__map_get(handle, key, (int64_t)default_val);
}

char* __map_get_str(int64_t handle, int64_t key, const char* default_val) {
    MagicMap* map = magic_map_ptr(handle);
    int32_t slot;
    char* copy;
    if (map == NULL || map->capacity == 0) {
        return magic_strdup(default_val);
    }
    slot = magic_map_find_slot(map, key, 0);
    if (slot < 0 || map->states[slot] != MAP_OCCUPIED) {
        return magic_strdup(default_val);
    }
    if (map->val_kind == MAGIC_KIND_STR) {
        copy = magic_strdup((const char*)(uintptr_t)map->vals[slot]);
        return copy == NULL ? magic_strdup(default_val) : copy;
    }
    return magic_strdup(default_val);
}

int32_t __map_set(int64_t handle, int64_t key, int64_t val) {
    MagicMap* map = magic_map_ptr(handle);
    int32_t slot;
    int64_t stored_key;
    int64_t stored_val;
    if (map == NULL) {
        return 0;
    }
    if (map->size * 2 >= map->capacity) {
        magic_map_grow(map);
    }
    slot = magic_map_find_slot(map, key, 1);
    if (map->states[slot] == MAP_OCCUPIED) {
        stored_val = val;
        if (map->val_kind == MAGIC_KIND_STR) {
            stored_val = (int64_t)(uintptr_t)magic_strdup((const char*)(uintptr_t)val);
            if (stored_val == 0) {
                return 0;
            }
            free((void*)(uintptr_t)map->vals[slot]);
        }
        map->vals[slot] = stored_val;
        return 1;
    }
    stored_key = key;
    stored_val = val;
    if (map->key_kind == MAGIC_KIND_STR) {
        stored_key = (int64_t)(uintptr_t)magic_strdup((const char*)(uintptr_t)key);
        if (stored_key == 0) {
            return 0;
        }
    }
    if (map->val_kind == MAGIC_KIND_STR) {
        stored_val = (int64_t)(uintptr_t)magic_strdup((const char*)(uintptr_t)val);
        if (stored_val == 0) {
            if (map->key_kind == MAGIC_KIND_STR) {
                free((void*)(uintptr_t)stored_key);
            }
            return 0;
        }
    }
    map->keys[slot] = stored_key;
    map->vals[slot] = stored_val;
    map->states[slot] = MAP_OCCUPIED;
    map->size++;
    return 1;
}

int32_t __map_remove(int64_t handle, int64_t key) {
    MagicMap* map = magic_map_ptr(handle);
    int32_t slot;
    if (map == NULL || map->capacity == 0) {
        return 0;
    }
    slot = magic_map_find_slot(map, key, 0);
    if (slot < 0 || map->states[slot] != MAP_OCCUPIED) {
        return 0;
    }
    if (map->key_kind == MAGIC_KIND_STR && map->keys[slot] != 0) {
        free((void*)(uintptr_t)map->keys[slot]);
    }
    if (map->val_kind == MAGIC_KIND_STR && map->vals[slot] != 0) {
        free((void*)(uintptr_t)map->vals[slot]);
    }
    map->keys[slot] = 0;
    map->vals[slot] = 0;
    map->states[slot] = MAP_TOMBSTONE;
    map->size--;
    return 1;
}

static void magic_set_rehash(MagicSet* set, int32_t new_cap) {
    int64_t* old_elems = set->elems;
    uint8_t* old_states = set->states;
    int32_t old_cap = set->capacity;
    int32_t i;

    set->capacity = new_cap;
    set->size = 0;
    set->elems = (int64_t*)calloc((size_t)new_cap, sizeof(int64_t));
    set->states = (uint8_t*)calloc((size_t)new_cap, sizeof(uint8_t));
    if (set->elems == NULL || set->states == NULL) {
        set->elems = old_elems;
        set->states = old_states;
        set->capacity = old_cap;
        return;
    }
    for (i = 0; i < old_cap; i++) {
        int32_t slot;
        if (old_states[i] != MAP_OCCUPIED) {
            continue;
        }
        slot = magic_set_find_slot(set, old_elems[i], 1);
        set->elems[slot] = old_elems[i];
        set->states[slot] = MAP_OCCUPIED;
        set->size++;
    }
    free(old_elems);
    free(old_states);
}

static void magic_set_grow(MagicSet* set) {
    int32_t new_cap = set->capacity < 8 ? 8 : set->capacity * 2;
    magic_set_rehash(set, new_cap);
}

int64_t __set_new(int32_t elem_kind) {
    MagicSet* set = (MagicSet*)calloc(1, sizeof(MagicSet));
    if (set == NULL) {
        return 0;
    }
    set->elem_kind = elem_kind;
    set->capacity = 8;
    set->elems = (int64_t*)calloc(8, sizeof(int64_t));
    set->states = (uint8_t*)calloc(8, sizeof(uint8_t));
    if (set->elems == NULL || set->states == NULL) {
        free(set->elems);
        free(set->states);
        free(set);
        return 0;
    }
    return (int64_t)(uintptr_t)set;
}

void __set_free(int64_t handle) {
    MagicSet* set = magic_set_ptr(handle);
    int32_t i;
    if (set == NULL) {
        return;
    }
    for (i = 0; i < set->capacity; i++) {
        if (set->states[i] == MAP_OCCUPIED && set->elem_kind == MAGIC_KIND_STR && set->elems[i] != 0) {
            free((void*)(uintptr_t)set->elems[i]);
        }
    }
    free(set->elems);
    free(set->states);
    free(set);
}

int32_t __set_len(int64_t handle) {
    MagicSet* set = magic_set_ptr(handle);
    if (set == NULL) {
        return 0;
    }
    return set->size;
}

static int32_t magic_set_find_slot(MagicSet* set, int64_t elem, int32_t for_insert) {
    uint64_t hash = magic_key_hash(set->elem_kind, elem);
    int32_t mask = set->capacity - 1;
    int32_t idx = (int32_t)(hash & (uint64_t)mask);
    int32_t first_tomb = -1;
    int32_t probes = 0;
    while (probes < set->capacity) {
        if (set->states[idx] == MAP_EMPTY) {
            if (for_insert) {
                return first_tomb >= 0 ? first_tomb : idx;
            }
            return idx;
        }
        if (set->states[idx] == MAP_TOMBSTONE) {
            if (first_tomb < 0) {
                first_tomb = idx;
            }
        } else if (magic_key_equal(set->elem_kind, set->elems[idx], elem)) {
            return idx;
        }
        idx = (idx + 1) & mask;
        probes++;
    }
    if (for_insert) {
        return first_tomb >= 0 ? first_tomb : 0;
    }
    return -1;
}

int32_t __set_contains(int64_t handle, int64_t elem) {
    MagicSet* set = magic_set_ptr(handle);
    int32_t slot;
    if (set == NULL || set->capacity == 0) {
        return 0;
    }
    slot = magic_set_find_slot(set, elem, 0);
    if (slot < 0) {
        return 0;
    }
    return set->states[slot] == MAP_OCCUPIED ? 1 : 0;
}

void __set_add(int64_t handle, int64_t elem) {
    MagicSet* set = magic_set_ptr(handle);
    int32_t slot;
    int64_t stored = elem;
    if (set == NULL) {
        return;
    }
    if (__set_contains(handle, elem) == 1) {
        return;
    }
    if (set->size * 2 >= set->capacity) {
        magic_set_grow(set);
    }
    slot = magic_set_find_slot(set, elem, 1);
    if (set->elem_kind == MAGIC_KIND_STR) {
        stored = (int64_t)(uintptr_t)magic_strdup((const char*)(uintptr_t)elem);
        if (stored == 0) {
            return;
        }
    }
    if (set->states[slot] == MAP_OCCUPIED) {
        if (set->elem_kind == MAGIC_KIND_STR && set->elems[slot] != elem) {
            free((void*)(uintptr_t)set->elems[slot]);
        }
        set->elems[slot] = stored;
        return;
    }
    set->elems[slot] = stored;
    set->states[slot] = MAP_OCCUPIED;
    set->size++;
}

int32_t __set_remove(int64_t handle, int64_t elem) {
    MagicSet* set = magic_set_ptr(handle);
    int32_t slot;
    if (set == NULL || set->capacity == 0) {
        return 0;
    }
    slot = magic_set_find_slot(set, elem, 0);
    if (slot < 0 || set->states[slot] != MAP_OCCUPIED) {
        return 0;
    }
    if (set->elem_kind == MAGIC_KIND_STR && set->elems[slot] != 0) {
        free((void*)(uintptr_t)set->elems[slot]);
    }
    set->elems[slot] = 0;
    set->states[slot] = MAP_TOMBSTONE;
    set->size--;
    return 1;
}

int32_t __map_has_str(int64_t handle, const char* key) {
    return __map_has(handle, (int64_t)(uintptr_t)key);
}

int32_t __map_set_str_int(int64_t handle, const char* key, int32_t val) {
    return __map_set(handle, (int64_t)(uintptr_t)key, (int64_t)val);
}

int32_t __map_set_str_str(int64_t handle, const char* key, const char* val) {
    return __map_set(handle, (int64_t)(uintptr_t)key, (int64_t)(uintptr_t)val);
}

int32_t __map_get_str_int(int64_t handle, const char* key, int32_t default_val) {
    return __map_get_int(handle, (int64_t)(uintptr_t)key, default_val);
}

char* __map_get_str_str(int64_t handle, const char* key, const char* default_val) {
    return __map_get_str(handle, (int64_t)(uintptr_t)key, default_val);
}

int32_t __map_remove_str(int64_t handle, const char* key) {
    return __map_remove(handle, (int64_t)(uintptr_t)key);
}

int32_t __map_has_int(int64_t handle, int64_t key) {
    return __map_has(handle, key);
}

int32_t __map_set_int_int(int64_t handle, int64_t key, int32_t val) {
    return __map_set(handle, key, (int64_t)val);
}

int32_t __map_get_int_int(int64_t handle, int64_t key, int32_t default_val) {
    return __map_get_int(handle, key, default_val);
}

int32_t __map_set_int_str(int64_t handle, int64_t key, const char* val) {
    return __map_set(handle, key, (int64_t)(uintptr_t)val);
}

char* __map_get_int_str(int64_t handle, int64_t key, const char* default_val) {
    return __map_get_str(handle, key, default_val);
}

int32_t __map_remove_int(int64_t handle, int64_t key) {
    return __map_remove(handle, key);
}

int32_t __set_contains_int(int64_t handle, int64_t elem) {
    return __set_contains(handle, elem);
}

void __set_add_int(int64_t handle, int64_t elem) {
    __set_add(handle, elem);
}

int32_t __set_remove_int(int64_t handle, int64_t elem) {
    return __set_remove(handle, elem);
}

int32_t __set_contains_str(int64_t handle, const char* elem) {
    return __set_contains(handle, (int64_t)(uintptr_t)elem);
}

void __set_add_str(int64_t handle, const char* elem) {
    __set_add(handle, (int64_t)(uintptr_t)elem);
}

int32_t __set_remove_str(int64_t handle, const char* elem) {
    return __set_remove(handle, (int64_t)(uintptr_t)elem);
}
