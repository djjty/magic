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

typedef enum {
    MAGIC_POLL_BACKEND_WSAPOLL = 0,
    MAGIC_POLL_BACKEND_POLL = 1,
} MagicPollBackendKind;

MagicPollBackendKind magic_poll_backend_kind(void);
const char* magic_poll_backend_name(void);

#endif
