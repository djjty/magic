/*
 * Magic runtime: file system bindings with opaque int64 handle table.
 * Handles are closed via __fs_close or magic_handle_close (class drop hook).
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <sys/stat.h>

#ifdef _WIN32
#include <direct.h>
#include <io.h>
#define MAGIC_STAT _stat
#define MAGIC_MKDIR(path) _mkdir(path)
#define MAGIC_RMDIR unlink
#else
#include <unistd.h>
#include <dirent.h>
#define MAGIC_STAT stat
#define MAGIC_MKDIR(path) mkdir(path, 0755)
#define MAGIC_RMDIR remove
#endif

#ifndef S_IFMT
#define S_IFMT _S_IFMT
#endif
#ifndef S_IFDIR
#define S_IFDIR _S_IFDIR
#endif

#define MAGIC_MAX_HANDLES 1024
#define MAGIC_SOCK_HANDLE_BASE 4096
#define MAGIC_MAX_SOCKETS 512

#if defined(_MSC_VER)
#define MAGIC_WEAK
#else
#define MAGIC_WEAK __attribute__((weak))
#endif

MAGIC_WEAK void magic_handle_close_ext(int64_t handle) {
    (void)handle;
}

typedef struct {
    int used;
    FILE* fp;
} MagicFileSlot;

static MagicFileSlot g_file_handles[MAGIC_MAX_HANDLES];

static int64_t magic_file_alloc(FILE* fp) {
    int i;
    if (fp == NULL) {
        return 0;
    }
    for (i = 1; i < MAGIC_MAX_HANDLES; i++) {
        if (!g_file_handles[i].used) {
            g_file_handles[i].used = 1;
            g_file_handles[i].fp = fp;
            return (int64_t)i;
        }
    }
    fclose(fp);
    return 0;
}

void magic_handle_close(int64_t handle) {
    if (handle <= 0) {
        return;
    }
    if (
        handle >= MAGIC_SOCK_HANDLE_BASE
        && handle < MAGIC_SOCK_HANDLE_BASE + MAGIC_MAX_SOCKETS
    ) {
        magic_handle_close_ext(handle);
        return;
    }
    if (handle >= MAGIC_MAX_HANDLES) {
        return;
    }
    if (!g_file_handles[handle].used) {
        return;
    }
    if (g_file_handles[handle].fp != NULL) {
        fclose(g_file_handles[handle].fp);
        g_file_handles[handle].fp = NULL;
    }
    g_file_handles[handle].used = 0;
}

static FILE* magic_file_ptr(int64_t handle) {
    if (handle <= 0 || handle >= MAGIC_MAX_HANDLES) {
        return NULL;
    }
    if (!g_file_handles[handle].used) {
        return NULL;
    }
    return g_file_handles[handle].fp;
}

int64_t __fs_open(const char* path, const char* mode) {
    FILE* fp;
    if (path == NULL || mode == NULL) {
        return 0;
    }
    fp = fopen(path, mode);
    return magic_file_alloc(fp);
}

int __fs_close(int64_t handle) {
    magic_handle_close(handle);
    return 0;
}

char* __fs_read_all(int64_t handle) {
    FILE* fp = magic_file_ptr(handle);
    long size;
    char* buf;
    size_t read_bytes;
    if (fp == NULL) {
        char* empty = (char*)malloc(1);
        if (empty != NULL) {
            empty[0] = '\0';
        }
        return empty;
    }
    if (fseek(fp, 0, SEEK_END) != 0) {
        char* empty = (char*)malloc(1);
        if (empty != NULL) {
            empty[0] = '\0';
        }
        return empty;
    }
    size = ftell(fp);
    if (size < 0) {
        size = 0;
    }
    if (fseek(fp, 0, SEEK_SET) != 0) {
        char* empty = (char*)malloc(1);
        if (empty != NULL) {
            empty[0] = '\0';
        }
        return empty;
    }
    buf = (char*)malloc((size_t)size + 1);
    if (buf == NULL) {
        return NULL;
    }
    read_bytes = fread(buf, 1, (size_t)size, fp);
    buf[read_bytes] = '\0';
    return buf;
}

int __fs_write(int64_t handle, const char* data) {
    FILE* fp = magic_file_ptr(handle);
    size_t len;
    size_t written;
    if (fp == NULL || data == NULL) {
        return 0;
    }
    len = strlen(data);
    written = fwrite(data, 1, len, fp);
    fflush(fp);
    return (int)written;
}

int __fs_flush(int64_t handle) {
    FILE* fp = magic_file_ptr(handle);
    if (fp == NULL) {
        return -1;
    }
    return fflush(fp) == 0 ? 0 : -1;
}

/* whence: 0 = start, 1 = current, 2 = end. */
int __fs_seek(int64_t handle, int64_t offset, int whence) {
    FILE* fp = magic_file_ptr(handle);
    int origin;
    if (fp == NULL) {
        return -1;
    }
    if (whence == 1) {
        origin = SEEK_CUR;
    } else if (whence == 2) {
        origin = SEEK_END;
    } else {
        origin = SEEK_SET;
    }
    if (fseek(fp, (long)offset, origin) != 0) {
        return -1;
    }
    return 0;
}

int64_t __fs_tell(int64_t handle) {
    FILE* fp = magic_file_ptr(handle);
    long pos;
    if (fp == NULL) {
        return -1;
    }
    pos = ftell(fp);
    if (pos < 0) {
        return -1;
    }
    return (int64_t)pos;
}

/* Next byte as 0..255, or -1 at end of file / on error. */
int __fs_read_byte(int64_t handle) {
    FILE* fp = magic_file_ptr(handle);
    int c;
    if (fp == NULL) {
        return -1;
    }
    c = fgetc(fp);
    if (c == EOF) {
        return -1;
    }
    return c & 0xff;
}

int __fs_write_byte(int64_t handle, int value) {
    FILE* fp = magic_file_ptr(handle);
    if (fp == NULL) {
        return 0;
    }
    if (fputc(value & 0xff, fp) == EOF) {
        return 0;
    }
    return 1;
}

int __fs_eof(int64_t handle) {
    FILE* fp = magic_file_ptr(handle);
    int c;
    if (fp == NULL) {
        return 1;
    }
    c = fgetc(fp);
    if (c == EOF) {
        return 1;
    }
    ungetc(c, fp);
    return 0;
}

/*
 * Streaming line reader. __fs_read_line consumes one line from the stream and
 * parks its bytes (newline stripped) in a shared buffer that __fs_line_byte
 * reads back; callers must copy the line out before the next __fs_read_line.
 * This keeps the intrinsic's return type an int, so no heap string crosses the
 * FFI boundary and nothing needs freeing on the Magic side.
 */
static char* g_line_buf = NULL;
static int g_line_len = 0;
static int g_line_cap = 0;

static int magic_line_reserve(int needed) {
    int new_cap;
    char* grown;
    if (g_line_cap >= needed) {
        return 1;
    }
    new_cap = g_line_cap > 0 ? g_line_cap : 128;
    while (new_cap < needed) {
        if (new_cap > (1 << 30)) {
            return 0;
        }
        new_cap *= 2;
    }
    grown = (char*)realloc(g_line_buf, (size_t)new_cap);
    if (grown == NULL) {
        return 0;
    }
    g_line_buf = grown;
    g_line_cap = new_cap;
    return 1;
}

int __fs_read_line(int64_t handle) {
    FILE* fp = magic_file_ptr(handle);
    int c;
    g_line_len = 0;
    if (fp == NULL) {
        return -1;
    }
    c = fgetc(fp);
    if (c == EOF) {
        return -1;
    }
    while (c != EOF && c != '\n') {
        if (!magic_line_reserve(g_line_len + 1)) {
            return g_line_len;
        }
        g_line_buf[g_line_len++] = (char)c;
        c = fgetc(fp);
    }
    /* Strip only the CR of a CRLF terminator; a lone CR mid-line is data. */
    if (g_line_len > 0 && g_line_buf[g_line_len - 1] == '\r') {
        g_line_len -= 1;
    }
    return g_line_len;
}

int __fs_line_byte(int index) {
    if (g_line_buf == NULL || index < 0 || index >= g_line_len) {
        return 0;
    }
    return (int)((unsigned char)g_line_buf[index]);
}

int __fs_exists(const char* path) {
    struct MAGIC_STAT st;
    if (path == NULL) {
        return 0;
    }
    return MAGIC_STAT(path, &st) == 0 ? 1 : 0;
}

int __fs_is_dir(const char* path) {
    struct MAGIC_STAT st;
    if (path == NULL) {
        return 0;
    }
    if (MAGIC_STAT(path, &st) != 0) {
        return 0;
    }
    return (st.st_mode & S_IFMT) == S_IFDIR ? 1 : 0;
}

/* Last-modification time in seconds since the Unix epoch, or -1. */
int64_t __fs_mtime(const char* path) {
    struct MAGIC_STAT st;
    if (path == NULL) {
        return -1;
    }
    if (MAGIC_STAT(path, &st) != 0) {
        return -1;
    }
    return (int64_t)st.st_mtime;
}

int __fs_rename(const char* src, const char* dst) {
    if (src == NULL || dst == NULL) {
        return -1;
    }
    if (rename(src, dst) != 0) {
        /* rename() refuses to clobber an existing target on Windows. */
        remove(dst);
        if (rename(src, dst) != 0) {
            return -1;
        }
    }
    return 0;
}

int __fs_rmdir(const char* path) {
    if (path == NULL) {
        return -1;
    }
#ifdef _WIN32
    return _rmdir(path);
#else
    return rmdir(path);
#endif
}

int __fs_remove(const char* path) {
    if (path == NULL) {
        return -1;
    }
    return MAGIC_RMDIR(path);
}

int __fs_mkdir(const char* path) {
    if (path == NULL) {
        return -1;
    }
    return MAGIC_MKDIR(path);
}

int64_t __fs_stat_size(const char* path) {
    struct MAGIC_STAT st;
    if (path == NULL) {
        return 0;
    }
    if (MAGIC_STAT(path, &st) != 0) {
        return 0;
    }
    return (int64_t)st.st_size;
}

static char* magic_strdup(const char* s) {
    size_t len;
    char* copy;
    if (s == NULL) {
        s = "";
    }
    len = strlen(s);
    copy = (char*)malloc(len + 1);
    if (copy == NULL) {
        return NULL;
    }
    memcpy(copy, s, len + 1);
    return copy;
}

static void magic_strbuf_append(char** buf, size_t* len, size_t* cap, const char* piece) {
    size_t piece_len;
    size_t need;
    char* next;
    if (piece == NULL) {
        return;
    }
    piece_len = strlen(piece);
    need = *len + piece_len + 2;
    if (*buf == NULL || *cap < need) {
        size_t new_cap = (*cap == 0) ? 64 : *cap;
        while (new_cap < need) {
            new_cap *= 2;
        }
        next = (char*)realloc(*buf, new_cap);
        if (next == NULL) {
            return;
        }
        *buf = next;
        *cap = new_cap;
    }
    if (*len > 0) {
        (*buf)[(*len)++] = '\n';
    }
    memcpy(*buf + *len, piece, piece_len);
    *len += piece_len;
    (*buf)[*len] = '\0';
}

char* __fs_list_dir(const char* path) {
#ifdef _WIN32
    char pattern[1024];
    struct _finddata_t entry;
    intptr_t h;
    char* buf = NULL;
    size_t len = 0;
    size_t cap = 0;
    size_t path_len;
    if (path == NULL) {
        return magic_strdup("");
    }
    path_len = strlen(path);
    if (path_len + 3 >= sizeof(pattern)) {
        return magic_strdup("");
    }
    memcpy(pattern, path, path_len);
    if (path_len > 0 && pattern[path_len - 1] != '\\' && pattern[path_len - 1] != '/') {
        pattern[path_len] = '\\';
        path_len++;
    }
    pattern[path_len] = '*';
    pattern[path_len + 1] = '\0';
    h = _findfirst(pattern, &entry);
    if (h == -1) {
        return magic_strdup("");
    }
    do {
        if (strcmp(entry.name, ".") == 0 || strcmp(entry.name, "..") == 0) {
            continue;
        }
        magic_strbuf_append(&buf, &len, &cap, entry.name);
    } while (_findnext(h, &entry) == 0);
    _findclose(h);
    if (buf == NULL) {
        return magic_strdup("");
    }
    return buf;
#else
    DIR* dir;
    struct dirent* ent;
    char* buf = NULL;
    size_t len = 0;
    size_t cap = 0;
    if (path == NULL) {
        return magic_strdup("");
    }
    dir = opendir(path);
    if (dir == NULL) {
        return magic_strdup("");
    }
    while ((ent = readdir(dir)) != NULL) {
        if (strcmp(ent->d_name, ".") == 0 || strcmp(ent->d_name, "..") == 0) {
            continue;
        }
        magic_strbuf_append(&buf, &len, &cap, ent->d_name);
    }
    closedir(dir);
    if (buf == NULL) {
        return magic_strdup("");
    }
    return buf;
#endif
}
