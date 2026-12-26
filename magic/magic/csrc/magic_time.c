/*
 * Magic runtime: wall clock, monotonic clock, and sleep helpers.
 */

#include <stdint.h>

#include <time.h>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#else
#include <unistd.h>
#endif

int64_t __time64(void) {
#ifdef _WIN32
    return (int64_t)time(NULL);
#else
    struct timespec ts;
    if (clock_gettime(CLOCK_REALTIME, &ts) != 0) {
        return (int64_t)time(NULL);
    }
    return (int64_t)ts.tv_sec;
#endif
}

int64_t __now_ms(void) {
#ifdef _WIN32
    FILETIME ft;
    ULARGE_INTEGER uli;
    GetSystemTimeAsFileTime(&ft);
    uli.LowPart = ft.dwLowDateTime;
    uli.HighPart = ft.dwHighDateTime;
    /* FILETIME is 100-ns intervals since 1601; convert to Unix epoch ms. */
    return (int64_t)(uli.QuadPart / 10000ULL - 11644473600000ULL);
#else
    struct timespec ts;
    if (clock_gettime(CLOCK_REALTIME, &ts) != 0) {
        return __time64() * 1000;
    }
    return (int64_t)ts.tv_sec * 1000 + (int64_t)ts.tv_nsec / 1000000;
#endif
}

int64_t __monotonic_ms(void) {
#ifdef _WIN32
    return (int64_t)GetTickCount64();
#else
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0) {
        return 0;
    }
    return (int64_t)ts.tv_sec * 1000 + (int64_t)ts.tv_nsec / 1000000;
#endif
}

int64_t __perf_counter(void) {
    return __monotonic_ms();
}

int __tz_local_offset_minutes(void) {
    time_t t = time(NULL);
    struct tm local_tm;
    struct tm utc_tm;

#ifdef _WIN32
    if (localtime_s(&local_tm, &t) != 0 || gmtime_s(&utc_tm, &t) != 0) {
        return 0;
    }
#else
    if (localtime_r(&t, &local_tm) == NULL || gmtime_r(&t, &utc_tm) == NULL) {
        return 0;
    }
#endif

    {
        int local_min = local_tm.tm_hour * 60 + local_tm.tm_min;
        int utc_min = utc_tm.tm_hour * 60 + utc_tm.tm_min;
        int diff = local_min - utc_min;
        if (local_tm.tm_yday != utc_tm.tm_yday) {
            if (local_tm.tm_yday > utc_tm.tm_yday) {
                diff += 24 * 60;
            } else {
                diff -= 24 * 60;
            }
        }
        return diff;
    }
}

int __sleep_ms(int ms) {
    if (ms <= 0) {
        return 0;
    }
#ifdef _WIN32
    Sleep((DWORD)ms);
#else
    struct timespec req;
    req.tv_sec = ms / 1000;
    req.tv_nsec = (long)(ms % 1000) * 1000000L;
    while (nanosleep(&req, &req) != 0) {
        /* retry on EINTR */
    }
#endif
    return ms;
}
