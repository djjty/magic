/*
 * Magic runtime: cwd, pid, setenv, stdout/stderr writes, platform string.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

#ifdef _WIN32
#include <direct.h>
#include <process.h>
#else
#include <unistd.h>
#endif

char* __getcwd(void) {
    char stack[4096];
    char* out;
    size_t len;
#ifdef _WIN32
    if (_getcwd(stack, (int)sizeof(stack)) == NULL) {
        stack[0] = '\0';
    }
#else
    if (getcwd(stack, sizeof(stack)) == NULL) {
        stack[0] = '\0';
    }
#endif
    len = strlen(stack);
    out = (char*)malloc(len + 1);
    if (out == NULL) {
        return NULL;
    }
    memcpy(out, stack, len + 1);
    return out;
}

int __getpid(void) {
#ifdef _WIN32
    return (int)_getpid();
#else
    return (int)getpid();
#endif
}

int __setenv(const char* name, const char* value) {
    char* combined;
    size_t name_len;
    size_t value_len;
    if (name == NULL || value == NULL) {
        return -1;
    }
#ifdef _WIN32
    name_len = strlen(name);
    value_len = strlen(value);
    combined = (char*)malloc(name_len + value_len + 2);
    if (combined == NULL) {
        return -1;
    }
    memcpy(combined, name, name_len);
    combined[name_len] = '=';
    memcpy(combined + name_len + 1, value, value_len + 1);
    if (_putenv(combined) != 0) {
        free(combined);
        return -1;
    }
    /* _putenv stores the pointer; do not free combined. */
    return 0;
#else
    return setenv(name, value, 1);
#endif
}

int __write_stderr(const char* text) {
    size_t len;
    if (text == NULL) {
        return 0;
    }
    len = strlen(text);
    if (len == 0) {
        return 0;
    }
    if (fwrite(text, 1, len, stderr) != len) {
        return -1;
    }
    return (int)len;
}

int __write_stdout(const char* text) {
    size_t len;
    if (text == NULL) {
        return 0;
    }
    len = strlen(text);
    if (len == 0) {
        return 0;
    }
    if (fwrite(text, 1, len, stdout) != len) {
        return -1;
    }
    return (int)len;
}

/*
 * Process-wide logging configuration. Magic has no mutable module-level state
 * yet (`static mut` is unimplemented), so the level and the file sink live here
 * and are reached through int-only accessors. The sink is an opaque __fs_open
 * handle so that the actual writing stays on the Magic side through __fs_write,
 * which borrows its string instead of consuming it.
 */
#define MAGIC_LOG_DEFAULT_LEVEL 1

static int g_log_level = MAGIC_LOG_DEFAULT_LEVEL;
static int64_t g_log_sink = 0;

int __log_set_level(int level) {
    g_log_level = level;
    return g_log_level;
}

int __log_get_level(void) {
    return g_log_level;
}

int64_t __log_set_sink(int64_t handle) {
    int64_t previous = g_log_sink;
    g_log_sink = handle;
    return previous;
}

int64_t __log_get_sink(void) {
    return g_log_sink;
}

/*
 * Wichmann-Hill generator. The default `random` entry points use this instead
 * of C rand() so that a seed produces the same stream on every platform.
 */
static int32_t g_wh_s0 = 1;
static int32_t g_wh_s1 = 1;
static int32_t g_wh_s2 = 1;

static int32_t magic_wh_seed_part(int32_t seed, int32_t modulus, int32_t salt) {
    int32_t value = (int32_t)(((int64_t)seed * 1103515245 + salt) % modulus);
    if (value < 0) {
        value = -value;
    }
    if (value == 0) {
        value = 1;
    }
    return value;
}

int __wh_seed(int seed) {
    g_wh_s0 = magic_wh_seed_part((int32_t)seed, 30268, 12345);
    g_wh_s1 = magic_wh_seed_part((int32_t)seed, 30306, 54321);
    g_wh_s2 = magic_wh_seed_part((int32_t)seed, 30322, 11111);
    return seed;
}

/* Uniform in [0, 2147483646]. */
int __wh_next(void) {
    int64_t mix;
    g_wh_s0 = (int32_t)(((int64_t)g_wh_s0 * 171) % 30269);
    g_wh_s1 = (int32_t)(((int64_t)g_wh_s1 * 172) % 30307);
    g_wh_s2 = (int32_t)(((int64_t)g_wh_s2 * 170) % 30323);
    mix = (int64_t)g_wh_s0 * 30307 + (int64_t)g_wh_s1 * 30269 + (int64_t)g_wh_s2;
    return (int32_t)(mix % 2147483647);
}

/* Uniform in [0.0, 1.0). */
double __wh_float(void) {
    double sum;
    (void)__wh_next();
    sum = (double)g_wh_s0 / 30269.0
        + (double)g_wh_s1 / 30307.0
        + (double)g_wh_s2 / 30323.0;
    return sum - (double)(int64_t)sum;
}

char* __platform(void) {
    static const char windows[] = "windows";
    static const char linux_name[] = "linux";
    char* out;
    const char* src;
    size_t len;
#ifdef _WIN32
    src = windows;
#else
    src = linux_name;
#endif
    len = strlen(src);
    out = (char*)malloc(len + 1);
    if (out == NULL) {
        return NULL;
    }
    memcpy(out, src, len + 1);
    return out;
}
