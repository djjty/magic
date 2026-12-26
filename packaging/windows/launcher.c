/*
 * Magic launcher (magic.exe / mago.exe / magic-lsp.exe / magic-dap.exe).
 *
 * A tiny native stub that:
 *   - derives the installation root from its own location (relocatable),
 *   - puts the bundled MinGW-w64 toolchain first on PATH so the JIT runtime
 *     and `magic build` can compile/link C without any system GCC,
 *   - scrubs host Python/conda environment variables,
 *   - runs the bundled CPython in isolated mode (`-I`) against runner.py.
 *
 * No hard-coded installation path is compiled in; moving the whole install
 * directory keeps every command working.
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

#define MAX_CMD_CHARS 32768

static const wchar_t *base_name(const wchar_t *path) {
    const wchar_t *slash = wcsrchr(path, L'\\');
    const wchar_t *fwd = wcsrchr(path, L'/');
    if (fwd != NULL && (slash == NULL || fwd > slash)) {
        slash = fwd;
    }
    return slash ? slash + 1 : path;
}

static int ends_with_ci(const wchar_t *text, const wchar_t *suffix) {
    size_t text_len = wcslen(text);
    size_t suffix_len = wcslen(suffix);
    if (text_len < suffix_len) {
        return 0;
    }
    return _wcsicmp(text + text_len - suffix_len, suffix) == 0;
}

/* Return a pointer to the first argument after the program name. */
static const wchar_t *arguments_start(const wchar_t *command_line) {
    const wchar_t *p = command_line;
    while (*p == L' ' || *p == L'\t') {
        p++;
    }
    if (*p == L'"') {
        p++;
        while (*p != L'\0' && *p != L'"') {
            p++;
        }
        if (*p == L'"') {
            p++;
        }
    } else {
        while (*p != L'\0' && *p != L' ' && *p != L'\t') {
            p++;
        }
    }
    return p;
}

static void fail(const wchar_t *message) {
    fwprintf(stderr, L"magic: %ls\n", message);
}

static void fail_path(const wchar_t *message, const wchar_t *path) {
    fwprintf(stderr, L"magic: %ls: %ls\n", message, path);
}

int main(void) {
    wchar_t exe_path[MAX_CMD_CHARS];
    DWORD exe_len = GetModuleFileNameW(NULL, exe_path, MAX_CMD_CHARS);
    if (exe_len == 0 || exe_len >= MAX_CMD_CHARS) {
        fail(L"could not determine the launcher path");
        return 2;
    }

    /* bin directory = exe path without the file name */
    wchar_t bin_dir[MAX_CMD_CHARS];
    wcsncpy(bin_dir, exe_path, MAX_CMD_CHARS - 1);
    bin_dir[MAX_CMD_CHARS - 1] = L'\0';
    wchar_t *last_slash = wcsrchr(bin_dir, L'\\');
    if (last_slash == NULL) {
        fail(L"could not determine the install directory");
        return 2;
    }
    *last_slash = L'\0';

    /* installation root = parent of bin\ */
    wchar_t root[MAX_CMD_CHARS];
    wcsncpy(root, bin_dir, MAX_CMD_CHARS - 1);
    root[MAX_CMD_CHARS - 1] = L'\0';
    if (ends_with_ci(root, L"\\bin") || ends_with_ci(root, L"/bin")) {
        root[wcslen(root) - 4] = L'\0';
    } else {
        wchar_t *up = wcsrchr(root, L'\\');
        if (up == NULL) {
            fail(L"could not determine the install directory");
            return 2;
        }
        *up = L'\0';
    }

    /* Which command was invoked? */
    wchar_t command[MAX_CMD_CHARS];
    wcsncpy(command, base_name(exe_path), MAX_CMD_CHARS - 1);
    command[MAX_CMD_CHARS - 1] = L'\0';
    wchar_t *dot = wcsrchr(command, L'.');
    if (dot != NULL) {
        *dot = L'\0';
    }
    if (!(_wcsicmp(command, L"magic") == 0 || _wcsicmp(command, L"mago") == 0 ||
          _wcsicmp(command, L"magic-lsp") == 0 || _wcsicmp(command, L"magic-dap") == 0)) {
        fwprintf(stderr,
                 L"magic: unknown command \"%ls\" (expected magic, mago, magic-lsp or magic-dap)\n",
                 command);
        return 2;
    }

    wchar_t python_exe[MAX_CMD_CHARS];
    wchar_t runner_py[MAX_CMD_CHARS];
    if (_snwprintf(python_exe, MAX_CMD_CHARS, L"%ls\\python\\python.exe", root) < 0 ||
        _snwprintf(runner_py, MAX_CMD_CHARS, L"%ls\\runner.py", root) < 0) {
        fail(L"install path is too long");
        return 2;
    }
    if (GetFileAttributesW(python_exe) == INVALID_FILE_ATTRIBUTES) {
        fail_path(L"bundled Python runtime is missing", python_exe);
        return 2;
    }
    if (GetFileAttributesW(runner_py) == INVALID_FILE_ATTRIBUTES) {
        fail_path(L"launcher script is missing", runner_py);
        return 2;
    }

    /*
     * Build: "<python>" -I -B -X utf8 "<root>\runner.py" <command> <args...>
     *
     * -B / PYTHONDONTWRITEBYTECODE keep the installed tree bytecode-free, so
     * an uninstall leaves no runtime-generated __pycache__ behind.  -X utf8
     * works even though -I implies -E (which would ignore PYTHONUTF8).
     */
    wchar_t cmdline[MAX_CMD_CHARS];
    int used = _snwprintf(cmdline, MAX_CMD_CHARS, L"\"%ls\" -I -B -X utf8 \"%ls\" %ls",
                          python_exe, runner_py, command);
    if (used < 0 || used >= MAX_CMD_CHARS) {
        fail(L"command line is too long");
        return 2;
    }
    size_t pos = (size_t)used;
    const wchar_t *rest = arguments_start(GetCommandLineW());
    size_t rest_len = wcslen(rest);
    if (pos + rest_len + 1 >= MAX_CMD_CHARS) {
        fail(L"command line is too long");
        return 2;
    }
    memcpy(cmdline + pos, rest, (rest_len + 1) * sizeof(wchar_t));

    /*
     * Put the bundled MinGW-w64 toolchain at the front of PATH.  Only this
     * process and its children see the change.  Both bin directories are
     * included because gcc locates as/ld via its sibling target directory.
     */
    wchar_t *old_path = (wchar_t *)malloc(MAX_CMD_CHARS * sizeof(wchar_t));
    if (old_path == NULL) {
        fail(L"out of memory");
        return 2;
    }
    DWORD old_len = GetEnvironmentVariableW(L"PATH", old_path, MAX_CMD_CHARS);
    if (old_len >= MAX_CMD_CHARS) {
        old_len = 0;
    }
    if (old_len == 0) {
        old_path[0] = L'\0';
    }

    size_t path_cap = MAX_CMD_CHARS + wcslen(root) * 2 + 64;
    wchar_t *new_path = (wchar_t *)malloc(path_cap * sizeof(wchar_t));
    if (new_path == NULL) {
        free(old_path);
        fail(L"out of memory");
        return 2;
    }
    int written = _snwprintf(
        new_path, path_cap,
        L"%ls\\mingw64\\bin;%ls\\mingw64\\x86_64-w64-mingw32\\bin%ls%ls",
        root, root, old_len > 0 ? L";" : L"", old_len > 0 ? old_path : L"");
    free(old_path);
    if (written < 0 || (size_t)written >= path_cap) {
        free(new_path);
        fail(L"PATH is too long");
        return 2;
    }
    SetEnvironmentVariableW(L"PATH", new_path);
    free(new_path);

    /* Keep host Python/conda settings from leaking into the bundled runtime. */
    static const wchar_t *const scrub[] = {
        L"PYTHONHOME", L"PYTHONPATH", L"PYTHONSTARTUP", L"PYTHONUSERBASE",
        L"PYTHONEXECUTABLE", L"__PYVENV_LAUNCHER__", L"VIRTUAL_ENV",
        L"CONDA_PREFIX", L"CONDA_DEFAULT_ENV", L"CONDA_EXE",
        L"CONDA_PYTHON_EXE", L"UV_PROJECT_ENVIRONMENT",
    };
    for (size_t i = 0; i < sizeof(scrub) / sizeof(scrub[0]); i++) {
        SetEnvironmentVariableW(scrub[i], NULL);
    }
    SetEnvironmentVariableW(L"PYTHONNOUSERSITE", L"1");
    SetEnvironmentVariableW(L"PYTHONUTF8", L"1");
    /* Honoured by child processes (e.g. the JIT worker invokes sys.executable
       without -I); the main interpreter gets -B explicitly above. */
    SetEnvironmentVariableW(L"PYTHONDONTWRITEBYTECODE", L"1");
    SetEnvironmentVariableW(L"MAGIC_INSTALL_ROOT", root);

    STARTUPINFOW startup;
    PROCESS_INFORMATION process;
    ZeroMemory(&startup, sizeof(startup));
    startup.cb = sizeof(startup);
    ZeroMemory(&process, sizeof(process));

    if (!CreateProcessW(python_exe, cmdline, NULL, NULL, TRUE, 0, NULL, NULL,
                        &startup, &process)) {
        wchar_t detail[256];
        _snwprintf(detail, 256, L"failed to start bundled Python (error %lu)",
                   (unsigned long)GetLastError());
        fail(detail);
        return 2;
    }

    WaitForSingleObject(process.hProcess, INFINITE);
    DWORD exit_code = 2;
    GetExitCodeProcess(process.hProcess, &exit_code);
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return (int)exit_code;
}
