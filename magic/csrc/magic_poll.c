/*
 * Magic runtime: event-loop wait (poll / WSAPoll) for pending socket operations.
 */

#include <stdint.h>
#include "magic_poll_backend.h"

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#else
#include <errno.h>
#include <poll.h>
#include <unistd.h>
#endif

extern int __sleep_ms(int32_t ms);

MagicPollBackendKind magic_poll_backend_kind(void) {
#ifdef _WIN32
    return MAGIC_POLL_BACKEND_WSAPOLL;
#else
    return MAGIC_POLL_BACKEND_POLL;
#endif
}

const char* magic_poll_backend_name(void) {
#ifdef _WIN32
    return "WSAPoll";
#else
    return "poll";
#endif
}

int32_t __poll_register_sock(int64_t handle) {
    return magic_sock_begin_io(handle);
}

int32_t __poll_wait_ms(int32_t ms) {
    int count = 0;
    int i;
#ifdef _WIN32
    WSAPOLLFD fds[MAGIC_MAX_SOCKETS];
#else
    struct pollfd fds[MAGIC_MAX_SOCKETS];
#endif
    for (i = 0; i < MAGIC_MAX_SOCKETS; ++i) {
        uintptr_t fd;
        int interest = magic_sock_take_interest(i, &fd);
        if (interest == 0) {
            continue;
        }
        fds[count].events = 0;
#ifdef _WIN32
        fds[count].fd = (SOCKET)fd;
        if (interest & MAGIC_POLL_READ) fds[count].events |= POLLRDNORM;
#else
        fds[count].fd = (int)fd;
        if (interest & MAGIC_POLL_READ) fds[count].events |= POLLIN;
#endif
        if (interest & MAGIC_POLL_WRITE) fds[count].events |= POLLOUT;
        fds[count++].revents = 0;
    }
    if (count == 0) {
        return __sleep_ms(ms);
    }
#ifdef _WIN32
    return WSAPoll(fds, (ULONG)count, ms) > 0;
#else
    return poll(fds, (nfds_t)count, ms) > 0;
#endif
}
