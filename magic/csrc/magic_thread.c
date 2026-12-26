/*
 * Magic runtime: OS threads, mutex, and int64-slot channel.
 * Cross-platform: Win32 threads + CRITICAL_SECTION, POSIX pthread.
 */

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <process.h>
#include <windows.h>
#else
#include <pthread.h>
#endif

typedef int32_t (*magic_fn_i32_i32)(int32_t);
typedef int64_t (*magic_thread_entry)(void*);
typedef void (*magic_thread_cancel)(void*);

typedef struct MagicList {
    int32_t len;
    int32_t cap;
    int64_t* data;
} MagicList;

typedef struct MagicThreadCtx {
    void* fn;
    int64_t arg;
    magic_thread_entry entry;
    void* env;
    int64_t result;
    int done;
    int failed;
#ifdef _WIN32
    HANDLE thread;
#else
    pthread_t thread;
#endif
} MagicThreadCtx;

typedef struct MagicMutex {
#ifdef _WIN32
    CRITICAL_SECTION cs;
#else
    pthread_mutex_t mu;
#endif
} MagicMutex;

typedef struct MagicChannel {
    int64_t* data;
    int32_t capacity;
    int32_t head;
    int32_t tail;
    int32_t count;
    int32_t closed;
#ifdef _WIN32
    CRITICAL_SECTION cs;
    CONDITION_VARIABLE not_empty;
    CONDITION_VARIABLE not_full;
#else
    pthread_mutex_t mu;
    pthread_cond_t not_empty;
    pthread_cond_t not_full;
#endif
} MagicChannel;

typedef struct ParChunkCtx {
    MagicList* list;
    magic_fn_i32_i32 fn;
    int32_t start;
    int32_t end;
    int64_t partial;
} ParChunkCtx;

/* Only completion status crosses threads; the exception itself stays here. */
static _Thread_local int32_t magic_error;
static _Thread_local int32_t magic_error_type;
static _Thread_local const char *magic_error_message;

void __thread_magic_raise(int32_t code, int32_t type, const char *message) {
    magic_error = code;
    magic_error_type = type;
    magic_error_message = message;
}

void __thread_magic_clear_error(void) {
    __thread_magic_raise(0, 0, NULL);
}

int32_t __thread_magic_get_error(void) {
    return magic_error;
}

int32_t __thread_magic_get_error_type(void) {
    return magic_error_type;
}

const char *__thread_magic_get_error_message(void) {
    return magic_error_message;
}

static int64_t list_len(MagicList* list) {
    if (list == NULL) {
        return 0;
    }
    return (int64_t)list->len;
}

static int64_t list_get_i64(MagicList* list, int32_t index) {
    if (list == NULL || index < 0 || index >= list->len || list->data == NULL) {
        return 0;
    }
    return list->data[index];
}

#ifdef _WIN32
static unsigned __stdcall magic_thread_trampoline(void* raw) {
#else
static void* magic_thread_trampoline(void* raw) {
#endif
    MagicThreadCtx* ctx = (MagicThreadCtx*)raw;
    if (ctx->entry != NULL) {
        ctx->result = ctx->entry(ctx->env);
    } else {
        magic_fn_i32_i32 callback = (magic_fn_i32_i32)ctx->fn;
        ctx->result = (int64_t)callback((int32_t)ctx->arg);
    }
    ctx->failed = magic_error != 0;
    ctx->done = 1;
#ifdef _WIN32
    return 0;
#else
    return NULL;
#endif
}

static int64_t magic_thread_start(MagicThreadCtx* ctx) {
#ifdef _WIN32
    ctx->thread = (HANDLE)_beginthreadex(NULL, 0, magic_thread_trampoline, ctx, 0, NULL);
    if (ctx->thread == NULL) {
        free(ctx);
        return 0;
    }
#else
    if (pthread_create(&ctx->thread, NULL, magic_thread_trampoline, ctx) != 0) {
        free(ctx);
        return 0;
    }
#endif
    return (int64_t)(uintptr_t)ctx;
}

int64_t __thread_spawn(void* fn, int64_t arg) {
    if (fn == NULL) {
        return 0;
    }
    MagicThreadCtx* ctx = (MagicThreadCtx*)calloc(1, sizeof(MagicThreadCtx));
    if (ctx == NULL) {
        return 0;
    }
    ctx->fn = fn;
    ctx->arg = arg;
    return magic_thread_start(ctx);
}

int64_t __thread_spawn_env(void* entry, void* env, void* cancel) {
    MagicThreadCtx* ctx = entry == NULL ? NULL : (MagicThreadCtx*)calloc(1, sizeof(MagicThreadCtx));
    if (ctx != NULL) {
        ctx->entry = (magic_thread_entry)entry;
        ctx->env = env;
        int64_t handle = magic_thread_start(ctx);
        if (handle != 0) {
            return handle;
        }
    }
    ((magic_thread_cancel)cancel)(env);
    return 0;
}

enum {
    MAGIC_JOIN_OK = 0,
    MAGIC_JOIN_WORKER_FAILED = 1,
    MAGIC_JOIN_START_FAILED = 3,
};

static int64_t magic_thread_join(int64_t handle, int32_t *status) {
    MagicThreadCtx* ctx = (MagicThreadCtx*)(uintptr_t)handle;
    if (ctx == NULL) {
        return status != NULL && *status == MAGIC_JOIN_START_FAILED ? -1 : 0;
    }
#ifdef _WIN32
    WaitForSingleObject(ctx->thread, INFINITE);
    CloseHandle(ctx->thread);
#else
    pthread_join(ctx->thread, NULL);
#endif
    int64_t result = ctx->result;
    if (status != NULL) {
        int failed = !ctx->done || ctx->failed;
        *status = failed ? MAGIC_JOIN_WORKER_FAILED : MAGIC_JOIN_OK;
        if (failed) {
            result = -1;
        }
    }
    free(ctx);
    return result;
}

int64_t __thread_join(int64_t handle) {
    return magic_thread_join(handle, NULL);
}

int64_t __thread_join_checked(int64_t handle, int32_t *status) {
    return magic_thread_join(handle, status);
}

int64_t __mutex_new(void) {
    MagicMutex* mu = (MagicMutex*)malloc(sizeof(MagicMutex));
    if (mu == NULL) {
        return 0;
    }
#ifdef _WIN32
    InitializeCriticalSection(&mu->cs);
#else
    pthread_mutex_init(&mu->mu, NULL);
#endif
    return (int64_t)(uintptr_t)mu;
}

void __mutex_lock(int64_t handle) {
    MagicMutex* mu = (MagicMutex*)(uintptr_t)handle;
    if (mu == NULL) {
        return;
    }
#ifdef _WIN32
    EnterCriticalSection(&mu->cs);
#else
    pthread_mutex_lock(&mu->mu);
#endif
}

void __mutex_unlock(int64_t handle) {
    MagicMutex* mu = (MagicMutex*)(uintptr_t)handle;
    if (mu == NULL) {
        return;
    }
#ifdef _WIN32
    LeaveCriticalSection(&mu->cs);
#else
    pthread_mutex_unlock(&mu->mu);
#endif
}

void __mutex_free(int64_t handle) {
    MagicMutex* mu = (MagicMutex*)(uintptr_t)handle;
    if (mu == NULL) {
        return;
    }
#ifdef _WIN32
    DeleteCriticalSection(&mu->cs);
#else
    pthread_mutex_destroy(&mu->mu);
#endif
    free(mu);
}

int64_t __chan_new(int64_t capacity) {
    if (capacity <= 0) {
        capacity = 64;
    }
    MagicChannel* ch = (MagicChannel*)malloc(sizeof(MagicChannel));
    if (ch == NULL) {
        return 0;
    }
    memset(ch, 0, sizeof(MagicChannel));
    ch->capacity = (int32_t)capacity;
    ch->data = (int64_t*)malloc((size_t)capacity * sizeof(int64_t));
    if (ch->data == NULL) {
        free(ch);
        return 0;
    }
#ifdef _WIN32
    InitializeCriticalSection(&ch->cs);
    InitializeConditionVariable(&ch->not_empty);
    InitializeConditionVariable(&ch->not_full);
#else
    pthread_mutex_init(&ch->mu, NULL);
    pthread_cond_init(&ch->not_empty, NULL);
    pthread_cond_init(&ch->not_full, NULL);
#endif
    return (int64_t)(uintptr_t)ch;
}

int32_t __chan_send(int64_t handle, int64_t value) {
    MagicChannel* ch = (MagicChannel*)(uintptr_t)handle;
    if (ch == NULL) {
        return 0;
    }
#ifdef _WIN32
    EnterCriticalSection(&ch->cs);
    while (ch->count >= ch->capacity && !ch->closed) {
        SleepConditionVariableCS(&ch->not_full, &ch->cs, INFINITE);
    }
    if (ch->closed) {
        LeaveCriticalSection(&ch->cs);
        return 0;
    }
    ch->data[ch->tail] = value;
    ch->tail = (ch->tail + 1) % ch->capacity;
    ch->count++;
    WakeConditionVariable(&ch->not_empty);
    LeaveCriticalSection(&ch->cs);
#else
    pthread_mutex_lock(&ch->mu);
    while (ch->count >= ch->capacity && !ch->closed) {
        pthread_cond_wait(&ch->not_full, &ch->mu);
    }
    if (ch->closed) {
        pthread_mutex_unlock(&ch->mu);
        return 0;
    }
    ch->data[ch->tail] = value;
    ch->tail = (ch->tail + 1) % ch->capacity;
    ch->count++;
    pthread_cond_signal(&ch->not_empty);
    pthread_mutex_unlock(&ch->mu);
#endif
    return 1;
}

int64_t __chan_recv(int64_t handle) {
    MagicChannel* ch = (MagicChannel*)(uintptr_t)handle;
    if (ch == NULL) {
        return 0;
    }
#ifdef _WIN32
    EnterCriticalSection(&ch->cs);
    while (ch->count == 0 && !ch->closed) {
        SleepConditionVariableCS(&ch->not_empty, &ch->cs, INFINITE);
    }
    if (ch->count == 0) {
        LeaveCriticalSection(&ch->cs);
        return 0;
    }
    int64_t value = ch->data[ch->head];
    ch->head = (ch->head + 1) % ch->capacity;
    ch->count--;
    WakeConditionVariable(&ch->not_full);
    LeaveCriticalSection(&ch->cs);
#else
    pthread_mutex_lock(&ch->mu);
    while (ch->count == 0 && !ch->closed) {
        pthread_cond_wait(&ch->not_empty, &ch->mu);
    }
    if (ch->count == 0) {
        pthread_mutex_unlock(&ch->mu);
        return 0;
    }
    int64_t value = ch->data[ch->head];
    ch->head = (ch->head + 1) % ch->capacity;
    ch->count--;
    pthread_cond_signal(&ch->not_full);
    pthread_mutex_unlock(&ch->mu);
#endif
    return value;
}

void __chan_close(int64_t handle) {
    MagicChannel* ch = (MagicChannel*)(uintptr_t)handle;
    if (ch == NULL) {
        return;
    }
#ifdef _WIN32
    EnterCriticalSection(&ch->cs);
    ch->closed = 1;
    WakeAllConditionVariable(&ch->not_empty);
    WakeAllConditionVariable(&ch->not_full);
    LeaveCriticalSection(&ch->cs);
#else
    pthread_mutex_lock(&ch->mu);
    ch->closed = 1;
    pthread_cond_broadcast(&ch->not_empty);
    pthread_cond_broadcast(&ch->not_full);
    pthread_mutex_unlock(&ch->mu);
#endif
}

#ifdef _WIN32
static unsigned __stdcall par_chunk_trampoline(void* raw) {
#else
static void* par_chunk_trampoline(void* raw) {
#endif
    ParChunkCtx* ctx = (ParChunkCtx*)raw;
    int64_t partial = 0;
    int32_t i;
    for (i = ctx->start; i < ctx->end; i++) {
        int32_t elem = (int32_t)list_get_i64(ctx->list, i);
        if (ctx->fn != NULL) {
            partial += (int64_t)ctx->fn(elem);
        } else {
            partial += (int64_t)elem;
        }
    }
    ctx->partial = partial;
#ifdef _WIN32
    return 0;
#else
    return NULL;
#endif
}

int64_t __par_for_sum_i32(void* list_ptr, void* map_fn, int32_t num_threads) {
    MagicList* list = (MagicList*)list_ptr;
    int32_t len;
    int32_t threads;
    int32_t t;
    int64_t total = 0;

    if (list == NULL || list->len <= 0) {
        return 0;
    }
    len = list->len;
    threads = num_threads;
    if (threads <= 0) {
        threads = 4;
    }
    if (threads > len) {
        threads = len;
    }
    if (threads == 1) {
        magic_fn_i32_i32 fn = (magic_fn_i32_i32)map_fn;
        for (t = 0; t < len; t++) {
            int32_t elem = (int32_t)list_get_i64(list, t);
            if (fn != NULL) {
                total += (int64_t)fn(elem);
            } else {
                total += (int64_t)elem;
            }
        }
        return total;
    }

    {
        ParChunkCtx* contexts = (ParChunkCtx*)calloc((size_t)threads, sizeof(ParChunkCtx));
#ifdef _WIN32
        HANDLE* handles = (HANDLE*)calloc((size_t)threads, sizeof(HANDLE));
#else
        pthread_t* handles = (pthread_t*)calloc((size_t)threads, sizeof(pthread_t));
#endif
        int32_t chunk = (len + threads - 1) / threads;
        if (contexts == NULL || handles == NULL) {
            free(contexts);
            free(handles);
            return 0;
        }

        for (t = 0; t < threads; t++) {
            int32_t start = t * chunk;
            int32_t end = start + chunk;
            if (start >= len) {
                break;
            }
            if (end > len) {
                end = len;
            }
            contexts[t].list = list;
            contexts[t].fn = (magic_fn_i32_i32)map_fn;
            contexts[t].start = start;
            contexts[t].end = end;
            contexts[t].partial = 0;
#ifdef _WIN32
            handles[t] = (HANDLE)_beginthreadex(
                NULL, 0, par_chunk_trampoline, &contexts[t], 0, NULL);
            if (handles[t] == NULL) {
                break;
            }
#else
            if (pthread_create(&handles[t], NULL, par_chunk_trampoline, &contexts[t]) != 0) {
                break;
            }
#endif
        }

        for (t = 0; t < threads; t++) {
#ifdef _WIN32
            if (handles[t] != NULL) {
                WaitForSingleObject(handles[t], INFINITE);
                CloseHandle(handles[t]);
            }
#else
            pthread_join(handles[t], NULL);
#endif
            total += contexts[t].partial;
        }

        free(contexts);
        free(handles);
    }
    return total;
}

/*
 * RFC 005 executor defaults (run_in_executor / __executor_submit):
 *   pool size: min(32, cpu_count + 4) — MVP uses single worker queue
 *   queue depth: 256 submissions
 *   shutdown: workers joined when process exits
 */
int64_t __executor_submit(void* fn, int64_t arg) {
    return __thread_spawn(fn, arg);
}

int32_t __executor_poll(int64_t handle) {
    MagicThreadCtx* ctx = (MagicThreadCtx*)(uintptr_t)handle;
    if (ctx == NULL) {
        return 0;
    }
    return ctx->done ? 1 : 0;
}

int32_t __executor_result(int64_t handle) {
    return (int32_t)__thread_join(handle);
}
