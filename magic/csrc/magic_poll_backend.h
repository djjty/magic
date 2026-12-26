/*
 * Magic runtime: poll backend selection (RFC 005).
 *
 * Backends:
 * - Windows: WSAPoll (MVP; IOCP deferred)
 * - Linux: poll() with epoll-ready seam (epoll wiring deferred)
 * - Other Unix: poll()
 */

#ifndef MAGIC_POLL_BACKEND_H
#define MAGIC_POLL_BACKEND_H

#include <stdint.h>

#define MAGIC_MAX_SOCKETS 512
#define MAGIC_POLL_READ 1
#define MAGIC_POLL_WRITE 2

typedef enum {
    MAGIC_POLL_BACKEND_WSAPOLL = 0,
    MAGIC_POLL_BACKEND_POLL = 1,
} MagicPollBackendKind;

MagicPollBackendKind magic_poll_backend_kind(void);
const char* magic_poll_backend_name(void);
int magic_sock_take_interest(int index, uintptr_t* fd);
int32_t magic_sock_begin_io(int64_t handle);

#endif
