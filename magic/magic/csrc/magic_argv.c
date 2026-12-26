/*
 * Magic runtime: process argv capture and stdin line reading.
 * Used by AOT main wrapper (magic_set_argv) and JIT (Python sets argv before run).
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

static int g_argc = 0;
static char** g_argv = NULL;
static char** g_argv_owned = NULL;

static void magic_free_argv_storage(void) {
    int i;
    if (g_argv_owned != NULL) {
        for (i = 0; i < g_argc; i++) {
            if (g_argv_owned[i] != NULL) {
                free(g_argv_owned[i]);
            }
        }
        free(g_argv_owned);
        g_argv_owned = NULL;
    }
    g_argv = NULL;
    g_argc = 0;
}

void magic_set_argv(int argc, char** argv) {
    int i;
    magic_free_argv_storage();
    if (argc <= 0 || argv == NULL) {
        return;
    }
    g_argc = argc;
    g_argv_owned = (char**)malloc((size_t)argc * sizeof(char*));
    if (g_argv_owned == NULL) {
        g_argc = 0;
        return;
    }
    for (i = 0; i < argc; i++) {
        if (argv[i] == NULL) {
            g_argv_owned[i] = NULL;
        } else {
            g_argv_owned[i] = (char*)malloc(strlen(argv[i]) + 1);
            if (g_argv_owned[i] != NULL) {
                strcpy(g_argv_owned[i], argv[i]);
            }
        }
    }
    g_argv = g_argv_owned;
}

int magic_argc(void) {
    return g_argc;
}

char* magic_argv_at(int index) {
    if (g_argv == NULL || index < 0 || index >= g_argc) {
        return "";
    }
    if (g_argv[index] == NULL) {
        return "";
    }
    return g_argv[index];
}

char* magic_argv_strdup(int index) {
    const char* src = magic_argv_at(index);
    size_t len;
    char* copy;
    if (src == NULL) {
        src = "";
    }
    len = strlen(src);
    copy = (char*)malloc(len + 1);
    if (copy == NULL) {
        return NULL;
    }
    memcpy(copy, src, len + 1);
    return copy;
}

char* magic_read_stdin_line(void) {
    size_t cap = 128;
    size_t len = 0;
    char* buf = (char*)malloc(cap);
    int ch;
    if (buf == NULL) {
        return NULL;
    }
    while ((ch = fgetc(stdin)) != EOF) {
        if (len + 2 > cap) {
            char* next;
            cap *= 2;
            next = (char*)realloc(buf, cap);
            if (next == NULL) {
                free(buf);
                return NULL;
            }
            buf = next;
        }
        if (ch == '\n') {
            break;
        }
        if (ch == '\r') {
            continue;
        }
        buf[len++] = (char)ch;
    }
    buf[len] = '\0';
    return buf;
}

typedef struct {
    int32_t len;
    int32_t cap;
    int64_t* data;
} MagicArgvList;

void* magic_get_argv_list(void) {
    int32_t argc = (int32_t)magic_argc();
    MagicArgvList* list = (MagicArgvList*)malloc(sizeof(MagicArgvList));
    int32_t i;
    if (list == NULL) {
        return NULL;
    }
    list->len = argc;
    list->cap = argc;
    if (argc <= 0) {
        list->data = NULL;
        return list;
    }
    list->data = (int64_t*)malloc((size_t)argc * sizeof(int64_t));
    if (list->data == NULL) {
        free(list);
        return NULL;
    }
    for (i = 0; i < argc; i++) {
        char* copied = magic_argv_strdup(i);
        list->data[i] = (int64_t)(uintptr_t)copied;
    }
    return list;
}
