/*
 * magic-env.exe - safely add/remove one directory in the current user's PATH.
 *
 * Why a native helper instead of Inno Setup Pascal Script?
 *   The build/verification machine runs Windows PowerShell 5.1 under a managed
 *   environment whose HKCU PATH contains non-ASCII entries (e.g. 微信web开发者工具).
 *   Inno Setup 6.0.5's Pascal string registry round-trip mangled a character
 *   after those entries ("C:\Users\..." became "C:\Use;s\...").  Doing the
 *   read-modify-write with the Win32 Unicode registry APIs keeps every other
 *   PATH entry byte-for-byte identical, preserves REG_SZ/REG_EXPAND_SZ type,
 *   and broadcasts WM_SETTINGCHANGE so new shells see the change immediately.
 *
 * Usage:
 *   magic-env.exe add    "<directory>"
 *   magic-env.exe remove "<directory>"
 *
 * Exit code 0 on success (including "nothing to do"), 1 on error.
 */
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif

#include <windows.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <wctype.h>

#define ENV_SUBKEY L"Environment"
#define ENV_VALUE L"Path"

static void report_failure(const wchar_t *action, LONG code) {
    fwprintf(stderr, L"magic-env: %ls failed (error %ld)\n", action, (long)code);
}

/* Normalise a PATH entry for comparison only: trim ASCII whitespace, strip
   surrounding quotes, strip trailing slashes, lowercase.  Never used to build
   the output string - untouched entries are copied verbatim. */
static wchar_t *normalize_entry(const wchar_t *text, size_t len) {
    size_t start = 0;
    size_t end = len;
    while (start < end && (text[start] == L' ' || text[start] == L'\t' || text[start] == L'\r' || text[start] == L'\n')) {
        start++;
    }
    while (end > start && (text[end - 1] == L' ' || text[end - 1] == L'\t' || text[end - 1] == L'\r' || text[end - 1] == L'\n')) {
        end--;
    }
    if (end - start >= 2 && text[start] == L'"' && text[end - 1] == L'"') {
        start++;
        end--;
    }
    while (end > start && (text[end - 1] == L'\\' || text[end - 1] == L'/')) {
        end--;
    }
    wchar_t *out = (wchar_t *)malloc((end - start + 1) * sizeof(wchar_t));
    if (out == NULL) {
        return NULL;
    }
    for (size_t i = 0; i < end - start; i++) {
        out[i] = (wchar_t)towlower((wint_t)text[start + i]);
    }
    out[end - start] = L'\0';
    return out;
}

static int segment_matches(const wchar_t *text, size_t len, const wchar_t *normalized_dir) {
    wchar_t *candidate = normalize_entry(text, len);
    if (candidate == NULL) {
        return 0;
    }
    int equal = (_wcsicmp(candidate, normalized_dir) == 0);
    free(candidate);
    return equal;
}

/* Read HKCU\Environment\Path verbatim.  On success returns 1; *value is NULL
   when the value does not exist (or is not a string).  *type receives
   REG_SZ/REG_EXPAND_SZ (defaults to REG_EXPAND_SZ for new values). */
static int read_user_path(wchar_t **value, DWORD *type, int *exists) {
    *value = NULL;
    *exists = 0;
    *type = REG_EXPAND_SZ;

    HKEY key = NULL;
    LONG rc = RegOpenKeyExW(HKEY_CURRENT_USER, ENV_SUBKEY, 0, KEY_QUERY_VALUE, &key);
    if (rc == ERROR_FILE_NOT_FOUND) {
        return 1;
    }
    if (rc != ERROR_SUCCESS) {
        SetLastError((DWORD)rc);
        return 0;
    }

    DWORD actual_type = 0;
    DWORD size = 0;
    rc = RegQueryValueExW(key, ENV_VALUE, NULL, &actual_type, NULL, &size);
    if (rc == ERROR_FILE_NOT_FOUND) {
        RegCloseKey(key);
        return 1;
    }
    if (rc != ERROR_SUCCESS) {
        RegCloseKey(key);
        SetLastError((DWORD)rc);
        return 0;
    }
    if (actual_type != REG_SZ && actual_type != REG_EXPAND_SZ) {
        /* Not a string PATH value; do not touch it. */
        RegCloseKey(key);
        return 1;
    }

    wchar_t *buffer = (wchar_t *)calloc(size + 2 * sizeof(wchar_t), 1);
    if (buffer == NULL) {
        RegCloseKey(key);
        SetLastError(ERROR_OUTOFMEMORY);
        return 0;
    }
    DWORD got = size;
    rc = RegQueryValueExW(key, ENV_VALUE, NULL, &actual_type, (LPBYTE)buffer, &got);
    RegCloseKey(key);
    if (rc != ERROR_SUCCESS) {
        free(buffer);
        SetLastError((DWORD)rc);
        return 0;
    }
    buffer[got / sizeof(wchar_t)] = L'\0';

    *value = buffer;
    *type = actual_type;
    *exists = 1;
    return 1;
}

static int write_user_path(const wchar_t *value, DWORD type) {
    HKEY key = NULL;
    LONG rc = RegCreateKeyExW(HKEY_CURRENT_USER, ENV_SUBKEY, 0, NULL, 0, KEY_SET_VALUE, NULL, &key, NULL);
    if (rc != ERROR_SUCCESS) {
        SetLastError((DWORD)rc);
        return 0;
    }
    DWORD bytes = (DWORD)((wcslen(value) + 1) * sizeof(wchar_t));
    rc = RegSetValueExW(key, ENV_VALUE, 0, type, (const BYTE *)value, bytes);
    RegCloseKey(key);
    if (rc != ERROR_SUCCESS) {
        SetLastError((DWORD)rc);
        return 0;
    }
    return 1;
}

static void notify_environment(void) {
    DWORD_PTR result = 0;
    SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, (LPARAM)L"Environment",
                        SMTO_ABORTIFHUNG, 5000, &result);
}

static int add_directory(const wchar_t *dir) {
    wchar_t *dir_norm = normalize_entry(dir, wcslen(dir));
    if (dir_norm == NULL || dir_norm[0] == L'\0') {
        free(dir_norm);
        SetLastError(ERROR_INVALID_PARAMETER);
        return 0;
    }

    wchar_t *current = NULL;
    DWORD type = REG_EXPAND_SZ;
    int exists = 0;
    if (!read_user_path(&current, &type, &exists)) {
        free(dir_norm);
        return 0;
    }

    size_t current_len = current ? wcslen(current) : 0;

    /* Already present?  (one of the entries, normalized, equals dir) */
    size_t start = 0;
    for (size_t i = 0; ; i++) {
        if (current == NULL || current[i] == L';' || current[i] == L'\0') {
            if (current != NULL && segment_matches(current + start, i - start, dir_norm)) {
                free(current);
                free(dir_norm);
                return 1;
            }
            if (current == NULL || current[i] == L'\0') {
                break;
            }
            start = i + 1;
        }
    }

    size_t dir_len = wcslen(dir);
    int need_separator = (current_len > 0 && current[current_len - 1] != L';');
    wchar_t *next = (wchar_t *)malloc((current_len + (need_separator ? 1 : 0) + dir_len + 1) * sizeof(wchar_t));
    if (next == NULL) {
        free(current);
        free(dir_norm);
        SetLastError(ERROR_OUTOFMEMORY);
        return 0;
    }
    if (current_len > 0) {
        memcpy(next, current, current_len * sizeof(wchar_t));
    }
    size_t pos = current_len;
    if (need_separator) {
        next[pos++] = L';';
    }
    memcpy(next + pos, dir, (dir_len + 1) * sizeof(wchar_t));

    int ok = write_user_path(next, type);
    if (ok) {
        notify_environment();
    } else {
        report_failure(L"write PATH", GetLastError());
    }
    free(next);
    free(current);
    free(dir_norm);
    return ok;
}

static int remove_directory(const wchar_t *dir) {
    wchar_t *dir_norm = normalize_entry(dir, wcslen(dir));
    if (dir_norm == NULL || dir_norm[0] == L'\0') {
        free(dir_norm);
        SetLastError(ERROR_INVALID_PARAMETER);
        return 0;
    }

    wchar_t *current = NULL;
    DWORD type = REG_EXPAND_SZ;
    int exists = 0;
    if (!read_user_path(&current, &type, &exists)) {
        free(dir_norm);
        return 0;
    }
    if (!exists || current == NULL) {
        free(current);
        free(dir_norm);
        return 1;
    }

    size_t len = wcslen(current);
    wchar_t *out = (wchar_t *)malloc((len + 2) * sizeof(wchar_t));
    if (out == NULL) {
        free(current);
        free(dir_norm);
        SetLastError(ERROR_OUTOFMEMORY);
        return 0;
    }
    size_t out_len = 0;
    int first = 1;
    size_t start = 0;
    for (size_t i = 0; ; i++) {
        if (current[i] == L';' || current[i] == L'\0') {
            size_t seg_len = i - start;
            if (!segment_matches(current + start, seg_len, dir_norm)) {
                if (!first) {
                    out[out_len++] = L';';
                }
                if (seg_len > 0) {
                    memcpy(out + out_len, current + start, seg_len * sizeof(wchar_t));
                    out_len += seg_len;
                }
                first = 0;
            }
            if (current[i] == L'\0') {
                break;
            }
            start = i + 1;
        }
    }
    out[out_len] = L'\0';

    int ok = 1;
    if (out_len != len || wcscmp(out, current) != 0) {
        ok = write_user_path(out, type);
        if (ok) {
            notify_environment();
        } else {
            report_failure(L"write PATH", GetLastError());
        }
    }
    free(out);
    free(current);
    free(dir_norm);
    return ok;
}

int wmain(int argc, wchar_t **argv) {
    if (argc == 3 && _wcsicmp(argv[1], L"add") == 0) {
        if (!add_directory(argv[2])) {
            report_failure(L"add to PATH", GetLastError());
            return 1;
        }
        return 0;
    }
    if (argc == 3 && _wcsicmp(argv[1], L"remove") == 0) {
        if (!remove_directory(argv[2])) {
            report_failure(L"remove from PATH", GetLastError());
            return 1;
        }
        return 0;
    }
    fwprintf(stderr, L"usage: magic-env.exe <add|remove> <directory>\n");
    return 2;
}
