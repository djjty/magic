/*
 * Magic runtime: minimal subprocess helpers.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
#else
#include <signal.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

static char* process_strdup(const char* msg) {
    size_t n;
    char* buf;
    if (msg == NULL) {
        return NULL;
    }
    n = strlen(msg) + 1;
    buf = (char*)malloc(n);
    if (buf == NULL) {
        return NULL;
    }
    memcpy(buf, msg, n);
    return buf;
}

static char* process_read_all(FILE* fp) {
    char chunk[4096];
    char* buffer;
    size_t capacity;
    size_t total;
    size_t nread;

    buffer = (char*)malloc(4096);
    if (buffer == NULL) {
        return process_strdup("");
    }
    capacity = 4096;
    total = 0;

    while ((nread = fread(chunk, 1, sizeof(chunk), fp)) > 0) {
        if (total + nread + 1 > capacity) {
            size_t new_cap = capacity;
            char* grown;
            while (new_cap < total + nread + 1) {
                new_cap *= 2;
            }
            grown = (char*)realloc(buffer, new_cap);
            if (grown == NULL) {
                free(buffer);
                return process_strdup("");
            }
            buffer = grown;
            capacity = new_cap;
        }
        memcpy(buffer + total, chunk, nread);
        total += nread;
    }
    buffer[total] = '\0';
    return buffer;
}

int __process_run(const char* cmd) {
    int status;
    if (cmd == NULL || cmd[0] == '\0') {
        return -1;
    }
#ifdef _WIN32
    status = system(cmd);
    if (status == -1) {
        return -1;
    }
    return status;
#else
    status = system(cmd);
    if (status == -1) {
        return -1;
    }
    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    return status;
#endif
}

/*
 * Run `cmd` through the platform shell, killing it after `timeout_ms`.
 * Returns the exit code, -1 when the process could not be started, or -2 when
 * the timeout fired. A timeout of 0 or less means "wait forever".
 */
int __process_run_timeout(const char* cmd, int timeout_ms) {
    if (cmd == NULL || cmd[0] == '\0') {
        return -1;
    }
    if (timeout_ms <= 0) {
        return __process_run(cmd);
    }
#ifdef _WIN32
    {
        STARTUPINFOA startup;
        PROCESS_INFORMATION process;
        char* line;
        size_t prefix_len = 8; /* "cmd /C " plus NUL */
        DWORD wait_result;
        DWORD exit_code = 0;

        line = (char*)malloc(strlen(cmd) + prefix_len);
        if (line == NULL) {
            return -1;
        }
        memcpy(line, "cmd /C ", 7);
        memcpy(line + 7, cmd, strlen(cmd) + 1);

        memset(&startup, 0, sizeof(startup));
        startup.cb = sizeof(startup);
        memset(&process, 0, sizeof(process));

        if (!CreateProcessA(NULL, line, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &process)) {
            free(line);
            return -1;
        }
        free(line);

        wait_result = WaitForSingleObject(process.hProcess, (DWORD)timeout_ms);
        if (wait_result == WAIT_TIMEOUT) {
            TerminateProcess(process.hProcess, 1);
            WaitForSingleObject(process.hProcess, 2000);
            CloseHandle(process.hThread);
            CloseHandle(process.hProcess);
            return -2;
        }
        if (!GetExitCodeProcess(process.hProcess, &exit_code)) {
            exit_code = (DWORD)-1;
        }
        CloseHandle(process.hThread);
        CloseHandle(process.hProcess);
        return (int)exit_code;
    }
#else
    {
        pid_t child = fork();
        int elapsed = 0;
        int status = 0;

        if (child < 0) {
            return -1;
        }
        if (child == 0) {
            execl("/bin/sh", "sh", "-c", cmd, (char*)NULL);
            _exit(127);
        }
        while (elapsed < timeout_ms) {
            pid_t done = waitpid(child, &status, WNOHANG);
            if (done == child) {
                if (WIFEXITED(status)) {
                    return WEXITSTATUS(status);
                }
                return status;
            }
            if (done < 0) {
                return -1;
            }
            usleep(5000);
            elapsed += 5;
        }
        kill(child, SIGKILL);
        waitpid(child, &status, 0);
        return -2;
    }
#endif
}

char* __process_run_capture(const char* cmd) {
    FILE* fp;
    char* output;
    if (cmd == NULL || cmd[0] == '\0') {
        return process_strdup("");
    }
#ifdef _WIN32
    {
        char wrapped[8192];
        if (snprintf(wrapped, sizeof(wrapped), "cmd /C \"%s\"", cmd) >= (int)sizeof(wrapped)) {
            return process_strdup("");
        }
        fp = _popen(wrapped, "r");
    }
#else
    fp = popen(cmd, "r");
#endif
    if (fp == NULL) {
        return process_strdup("");
    }
    output = process_read_all(fp);
#ifdef _WIN32
    _pclose(fp);
#else
    pclose(fp);
#endif
    return output != NULL ? output : process_strdup("");
}
