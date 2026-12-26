/* Thread-local bump regions. A view carries an arena id and payload address;
 * stale ids are never reused and no operation dereferences a stale address. */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef struct ArenaBlock {
    struct ArenaBlock *next;
    size_t used;
    size_t capacity;
    uint64_t data[];
} ArenaBlock;

typedef struct Arena {
    struct Arena *next;
    ArenaBlock *blocks;
    int64_t id;
} Arena;

typedef struct MagicList {
    int32_t len;
    int32_t cap;
    const int64_t *data;
} MagicList;

static _Thread_local Arena *arenas;
static _Thread_local int64_t next_id;

static Arena *find_arena(int64_t id) {
    for (Arena *arena = arenas; arena != NULL; arena = arena->next) {
        if (arena->id == id) {
            return arena;
        }
    }
    return NULL;
}

int64_t __arena_new(void) {
    if (next_id == INT64_MAX) {
        return 0;
    }
    Arena *arena = calloc(1, sizeof(*arena));
    if (arena == NULL) {
        return 0;
    }
    arena->id = ++next_id;
    arena->next = arenas;
    arenas = arena;
    return arena->id;
}

int32_t __arena_free(int64_t id) {
    Arena **link = &arenas;
    while (*link != NULL && (*link)->id != id) {
        link = &(*link)->next;
    }
    if (*link == NULL) {
        return 0;
    }
    Arena *arena = *link;
    *link = arena->next;
    while (arena->blocks != NULL) {
        ArenaBlock *block = arena->blocks;
        arena->blocks = block->next;
        free(block);
    }
    free(arena);
    return 1;
}

static void *arena_alloc(int64_t id, size_t size) {
    Arena *arena = find_arena(id);
    if (arena == NULL || size > SIZE_MAX - 7) {
        return NULL;
    }
    size_t aligned = (size + 7) & ~(size_t)7;
    ArenaBlock *block = arena->blocks;
    if (block == NULL || aligned > block->capacity - block->used) {
        size_t capacity = aligned > 4096 ? aligned : 4096;
        if (capacity > SIZE_MAX - sizeof(*block)) {
            return NULL;
        }
        block = calloc(1, sizeof(*block) + capacity);
        if (block == NULL) {
            return NULL;
        }
        block->next = arena->blocks;
        block->used = 0;
        block->capacity = capacity;
        arena->blocks = block;
    }
    void *result = (unsigned char *)block->data + block->used;
    block->used += aligned;
    return result;
}

int64_t __arena_alloc_str(int64_t id, const char *src) {
    if (src == NULL) {
        return 0;
    }
    size_t size = strlen(src) + 1;
    void *data = arena_alloc(id, size);
    if (data != NULL) {
        memcpy(data, src, size);
    }
    return (int64_t)(uintptr_t)data;
}

int64_t __arena_alloc_list(int64_t id, const void *raw) {
    const MagicList *src = raw;
    if (src == NULL || src->len < 0 || (size_t)src->len > SIZE_MAX / sizeof(int64_t)) {
        return 0;
    }
    size_t size = (size_t)src->len * sizeof(int64_t);
    void *data = arena_alloc(id, size);
    if (data != NULL && size != 0) {
        memcpy(data, src->data, size);
    }
    return (int64_t)(uintptr_t)data;
}

static const void *arena_view(int64_t id, int64_t address, size_t size) {
    Arena *arena = find_arena(id);
    uintptr_t ptr = (uintptr_t)address;
    if (arena != NULL && address != 0) {
        for (ArenaBlock *block = arena->blocks; block != NULL; block = block->next) {
            uintptr_t start = (uintptr_t)block->data;
            if (ptr >= start && ptr - start <= block->used &&
                size <= block->used - (ptr - start)) {
                return (const void *)ptr;
            }
        }
    }
    return NULL;
}

int32_t __arena_live(int64_t id) {
    return find_arena(id) != NULL;
}

char *__arena_str_copy(int64_t id, int64_t address, int32_t length) {
    if (length < 0) {
        return NULL;
    }
    size_t size = (size_t)length;
    const void *data = arena_view(id, address, size);
    char *result = data == NULL ? NULL : malloc(size + 1);
    if (result != NULL) {
        memcpy(result, data, size);
        result[size] = '\0';
    }
    return result;
}

int32_t __arena_list_get(int64_t id, int64_t address, int32_t index) {
    if (index < 0 || (size_t)index >= SIZE_MAX / sizeof(int64_t)) {
        return 0;
    }
    size_t offset = (size_t)index * sizeof(int64_t);
    const unsigned char *data = arena_view(id, address, offset + sizeof(int64_t));
    int64_t value = 0;
    if (data != NULL) {
        memcpy(&value, data + offset, sizeof(value));
    }
    return (int32_t)value;
}
