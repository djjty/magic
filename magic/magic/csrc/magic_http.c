/*
 * Magic HTTP client support.
 *
 * Provides char* __http_get / __http_post / __http_get_ex for HTTP/1.1
 * requests. Each returns a malloc()-allocated string that Magic owns and
 * releases with free() via magic_drop_str.
 *
 * On failure the returned string is a diagnostic message prefixed with
 * MAGIC_HTTP_ERROR_PREFIX. Because a server may legitimately return a body
 * that looks like anything at all, callers must use __http_last_error() to
 * decide whether the string is a response body or a diagnostic:
 *
 *     body = __http_get(url)
 *     if __http_last_error() != 0: body holds a diagnostic, not a body
 *
 * __http_last_status() exposes the HTTP status line code (0 when no response
 * was parsed).
 *
 * HTTPS is available only when this file is compiled with a TLS backend
 * enabled; see magic_tls.h. Without it https:// URLs fail with
 * MAGIC_HTTP_ERR_TLS_UNAVAILABLE instead of silently downgrading.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#pragma comment(lib, "ws2_32.lib")
typedef SOCKET magic_sock_t;
#define MAGIC_SOCK_INVALID INVALID_SOCKET
#define magic_closesocket closesocket
#else
#include <errno.h>
#include <netdb.h>
#include <sys/socket.h>
#include <sys/types.h>
#include <unistd.h>
typedef int magic_sock_t;
#define MAGIC_SOCK_INVALID (-1)
#define magic_closesocket close
#endif

#include "magic_tls.h"

#define HTTP_READ_CHUNK 4096
#define HTTP_MAX_RESPONSE (1024 * 1024)

#define MAGIC_HTTP_ERROR_PREFIX "magic-http-error: "

#define MAGIC_HTTP_OK 0
#define MAGIC_HTTP_ERR_INVALID_URL 1
#define MAGIC_HTTP_ERR_UNSUPPORTED_SCHEME 2
#define MAGIC_HTTP_ERR_TLS_UNAVAILABLE 3
#define MAGIC_HTTP_ERR_TLS_HANDSHAKE 4
#define MAGIC_HTTP_ERR_SOCKET_INIT 5
#define MAGIC_HTTP_ERR_CONNECT 6
#define MAGIC_HTTP_ERR_SEND 7
#define MAGIC_HTTP_ERR_RECV 8
#define MAGIC_HTTP_ERR_TOO_LARGE 9
#define MAGIC_HTTP_ERR_OUT_OF_MEMORY 10
#define MAGIC_HTTP_ERR_REQUEST_TOO_LONG 11

#if defined(_MSC_VER)
#define MAGIC_HTTP_THREAD_LOCAL __declspec(thread)
#elif defined(__GNUC__)
#define MAGIC_HTTP_THREAD_LOCAL __thread
#else
#define MAGIC_HTTP_THREAD_LOCAL
#endif

static MAGIC_HTTP_THREAD_LOCAL int g_http_last_error = MAGIC_HTTP_OK;
static MAGIC_HTTP_THREAD_LOCAL int g_http_last_status = 0;

/* URL scheme classification returned by http_parse_url. */
#define HTTP_SCHEME_PLAIN 0
#define HTTP_SCHEME_TLS 1

typedef struct {
    magic_sock_t sock;
    MagicTlsConn* tls;
} HttpStream;

static char* http_strdup(const char* msg) {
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

static int http_wsa_init(void) {
#ifdef _WIN32
    static int initialized = 0;
    WSADATA wsa;
    if (initialized) {
        return 0;
    }
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
        return -1;
    }
    initialized = 1;
#endif
    return 0;
}

/* Build "magic-http-error: <msg>" and record the machine-readable code. */
static char* http_error(int code, const char* msg) {
    size_t prefix_len = sizeof(MAGIC_HTTP_ERROR_PREFIX) - 1;
    size_t msg_len;
    char* buf;

    g_http_last_error = code;
    if (msg == NULL) {
        msg = "unknown failure";
    }
    msg_len = strlen(msg);
    buf = (char*)malloc(prefix_len + msg_len + 1);
    if (buf == NULL) {
        return http_strdup(MAGIC_HTTP_ERROR_PREFIX "out of memory");
    }
    memcpy(buf, MAGIC_HTTP_ERROR_PREFIX, prefix_len);
    memcpy(buf + prefix_len, msg, msg_len + 1);
    return buf;
}

static int http_parse_url(
    const char* url,
    int* scheme_out,
    char* host,
    size_t host_size,
    char* port,
    size_t port_size,
    char* path,
    size_t path_size
) {
    const char* host_start;
    const char* host_end;
    char* colon;
    size_t host_len;
    const char* default_port;

    if (url == NULL) {
        return -1;
    }
    if (strncmp(url, "https://", 8) == 0) {
        *scheme_out = HTTP_SCHEME_TLS;
        host_start = url + 8;
        default_port = "443";
    } else if (strncmp(url, "http://", 7) == 0) {
        *scheme_out = HTTP_SCHEME_PLAIN;
        host_start = url + 7;
        default_port = "80";
    } else {
        return -3;
    }

    host_end = strchr(host_start, '/');
    if (host_end == NULL) {
        host_end = host_start + strlen(host_start);
        if (snprintf(path, path_size, "/") >= (int)path_size) {
            return -1;
        }
    } else {
        if (snprintf(path, path_size, "%s", host_end) >= (int)path_size) {
            return -1;
        }
    }

    host_len = (size_t)(host_end - host_start);
    if (host_len == 0 || host_len >= host_size) {
        return -1;
    }
    memcpy(host, host_start, host_len);
    host[host_len] = '\0';

    colon = strchr(host, ':');
    if (colon != NULL) {
        *colon = '\0';
        if (snprintf(port, port_size, "%s", colon + 1) >= (int)port_size) {
            return -1;
        }
    } else if (snprintf(port, port_size, "%s", default_port) >= (int)port_size) {
        return -1;
    }
    return 0;
}

static int http_ascii_lower(int c) {
    return (c >= 'A' && c <= 'Z') ? c + ('a' - 'A') : c;
}

/* Case-insensitive header lookup restricted to [start, end). */
static const char* http_find_header(
    const char* start,
    const char* end,
    const char* name
) {
    size_t name_len = strlen(name);
    const char* cursor;
    if (end < start || (size_t)(end - start) < name_len) {
        return NULL;
    }
    for (cursor = start; (size_t)(end - cursor) >= name_len; ++cursor) {
        size_t i;
        for (i = 0; i < name_len; ++i) {
            if (http_ascii_lower((unsigned char)cursor[i]) !=
                http_ascii_lower((unsigned char)name[i])) {
                break;
            }
        }
        if (i == name_len) {
            return cursor + name_len;
        }
    }
    return NULL;
}

static int http_parse_status(const char* response, size_t response_len) {
    long code;
    char* endptr;
    if (response_len < 12 || strncmp(response, "HTTP/", 5) != 0) {
        return 0;
    }
    {
        const char* space = memchr(response, ' ', response_len);
        if (space == NULL) {
            return 0;
        }
        code = strtol(space + 1, &endptr, 10);
    }
    if (code < 100 || code > 599) {
        return 0;
    }
    return (int)code;
}

/* Decode a chunked body in place; returns the decoded length or -1. */
static long http_decode_chunked(char* body, size_t body_len) {
    size_t read_pos = 0;
    size_t write_pos = 0;

    while (read_pos < body_len) {
        char* endptr;
        unsigned long chunk_size;
        const char* line_end = memchr(body + read_pos, '\n', body_len - read_pos);
        if (line_end == NULL) {
            return -1;
        }
        chunk_size = strtoul(body + read_pos, &endptr, 16);
        if (endptr == body + read_pos) {
            return -1;
        }
        read_pos = (size_t)(line_end - body) + 1;
        if (chunk_size == 0) {
            break;
        }
        if (chunk_size > body_len - read_pos) {
            return -1;
        }
        memmove(body + write_pos, body + read_pos, chunk_size);
        write_pos += chunk_size;
        read_pos += chunk_size;
        /* Skip the CRLF that terminates the chunk data. */
        while (read_pos < body_len && (body[read_pos] == '\r' || body[read_pos] == '\n')) {
            ++read_pos;
        }
    }
    body[write_pos] = '\0';
    return (long)write_pos;
}

static char* http_extract_body(const char* response, size_t response_len) {
    const char* header_end;
    const char* body;
    size_t body_len;
    char* result;
    const char* cl_value;
    int chunked;

    g_http_last_status = http_parse_status(response, response_len);

    header_end = NULL;
    if (response_len >= 4) {
        size_t i;
        for (i = 0; i + 3 < response_len; ++i) {
            if (response[i] == '\r' && response[i + 1] == '\n' &&
                response[i + 2] == '\r' && response[i + 3] == '\n') {
                header_end = response + i + 4;
                break;
            }
        }
    }
    if (header_end == NULL) {
        return http_strdup(response);
    }

    body = header_end;
    body_len = response_len - (size_t)(header_end - response);

    chunked = 0;
    {
        const char* te_value = http_find_header(response, header_end, "transfer-encoding:");
        if (te_value != NULL && http_find_header(te_value, header_end, "chunked") != NULL) {
            chunked = 1;
        }
    }

    cl_value = http_find_header(response, header_end, "content-length:");
    if (!chunked && cl_value != NULL) {
        char* endptr;
        long content_length = strtol(cl_value, &endptr, 10);
        if (endptr != cl_value && content_length >= 0 && (size_t)content_length <= body_len) {
            body_len = (size_t)content_length;
        }
    }

    result = (char*)malloc(body_len + 1);
    if (result == NULL) {
        return http_error(MAGIC_HTTP_ERR_OUT_OF_MEMORY, "out of memory");
    }
    if (body_len > 0) {
        memcpy(result, body, body_len);
    }
    result[body_len] = '\0';

    if (chunked) {
        long decoded = http_decode_chunked(result, body_len);
        if (decoded < 0) {
            /* Leave the raw body in place rather than discarding the response. */
            result[body_len] = '\0';
        }
    }
    return result;
}

static int http_stream_write(HttpStream* stream, const char* data, int len) {
    int sent_total = 0;
    if (stream->tls != NULL) {
        return magic_tls_write(stream->tls, data, len);
    }
    while (sent_total < len) {
        int n;
#ifdef _WIN32
        n = send(stream->sock, data + sent_total, len - sent_total, 0);
        if (n == SOCKET_ERROR) {
            return -1;
        }
#else
        n = (int)send(stream->sock, data + sent_total, (size_t)(len - sent_total), 0);
        if (n < 0) {
            return -1;
        }
#endif
        if (n == 0) {
            break;
        }
        sent_total += n;
    }
    return sent_total;
}

static int http_stream_read(HttpStream* stream, char* out, int len) {
    if (stream->tls != NULL) {
        return magic_tls_read(stream->tls, out, len);
    }
#ifdef _WIN32
    {
        int received = recv(stream->sock, out, len, 0);
        return received == SOCKET_ERROR ? -1 : received;
    }
#else
    return (int)recv(stream->sock, out, (size_t)len, 0);
#endif
}

static void http_stream_close(HttpStream* stream) {
    if (stream->tls != NULL) {
        magic_tls_close(stream->tls);
        stream->tls = NULL;
    }
    if (stream->sock != MAGIC_SOCK_INVALID) {
        magic_closesocket(stream->sock);
        stream->sock = MAGIC_SOCK_INVALID;
    }
}

static char* http_read_response(HttpStream* stream) {
    char* buffer;
    size_t capacity;
    size_t total;
    int done;

    buffer = (char*)malloc(HTTP_READ_CHUNK);
    if (buffer == NULL) {
        return http_error(MAGIC_HTTP_ERR_OUT_OF_MEMORY, "out of memory");
    }
    capacity = HTTP_READ_CHUNK;
    total = 0;
    done = 0;

    while (!done) {
        char chunk[HTTP_READ_CHUNK];
        int received = http_stream_read(stream, chunk, (int)sizeof(chunk));
        if (received < 0) {
            if (total == 0) {
                free(buffer);
                return http_error(MAGIC_HTTP_ERR_RECV, "recv failed");
            }
            break;
        }
        if (received == 0) {
            break;
        }
        if (total + (size_t)received + 1 > HTTP_MAX_RESPONSE) {
            free(buffer);
            return http_error(MAGIC_HTTP_ERR_TOO_LARGE, "response too large");
        }
        if (total + (size_t)received + 1 > capacity) {
            size_t new_capacity = capacity;
            char* grown;
            while (new_capacity < total + (size_t)received + 1) {
                new_capacity *= 2;
            }
            grown = (char*)realloc(buffer, new_capacity);
            if (grown == NULL) {
                free(buffer);
                return http_error(MAGIC_HTTP_ERR_OUT_OF_MEMORY, "out of memory");
            }
            buffer = grown;
            capacity = new_capacity;
        }
        memcpy(buffer + total, chunk, (size_t)received);
        total += (size_t)received;
        buffer[total] = '\0';
    }

    {
        char* body = http_extract_body(buffer, total);
        free(buffer);
        return body;
    }
}

static void http_set_timeout(magic_sock_t sock, int timeout_ms) {
    if (timeout_ms <= 0) {
        return;
    }
#ifdef _WIN32
    {
        DWORD ms = (DWORD)timeout_ms;
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, (const char*)&ms, sizeof(ms));
        setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, (const char*)&ms, sizeof(ms));
    }
#else
    {
        struct timeval tv;
        tv.tv_sec = timeout_ms / 1000;
        tv.tv_usec = (timeout_ms % 1000) * 1000;
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
    }
#endif
}

static magic_sock_t http_connect_host(const char* host, const char* port, int timeout_ms) {
    struct addrinfo hints;
    struct addrinfo* result;
    struct addrinfo* cursor;
    magic_sock_t sock;

    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    hints.ai_protocol = IPPROTO_TCP;

    if (getaddrinfo(host, port, &hints, &result) != 0) {
        return MAGIC_SOCK_INVALID;
    }

    sock = MAGIC_SOCK_INVALID;
    for (cursor = result; cursor != NULL; cursor = cursor->ai_next) {
        sock = socket(cursor->ai_family, cursor->ai_socktype, cursor->ai_protocol);
        if (sock == MAGIC_SOCK_INVALID) {
            continue;
        }
        http_set_timeout(sock, timeout_ms);
        if (connect(sock, cursor->ai_addr, (int)cursor->ai_addrlen) == 0) {
            break;
        }
        magic_closesocket(sock);
        sock = MAGIC_SOCK_INVALID;
    }
    freeaddrinfo(result);
    return sock;
}

static char* http_do_request(
    const char* method,
    const char* url,
    const char* body,
    const char* extra_headers,
    int timeout_ms
) {
    char host[256];
    char port[16];
    char path[2048];
    HttpStream stream;
    char request[8192];
    int request_len;
    int parse_status;
    int scheme = HTTP_SCHEME_PLAIN;
    const char* safe_body;
    size_t body_len;

    g_http_last_error = MAGIC_HTTP_OK;
    g_http_last_status = 0;

    if (method == NULL) {
        method = "GET";
    }
    if (body == NULL) {
        body = "";
    }
    if (extra_headers == NULL) {
        extra_headers = "";
    }
    safe_body = body;
    body_len = strlen(safe_body);

    if (http_wsa_init() != 0) {
        return http_error(MAGIC_HTTP_ERR_SOCKET_INIT, "Winsock initialization failed");
    }

    parse_status = http_parse_url(
        url,
        &scheme,
        host,
        sizeof(host),
        port,
        sizeof(port),
        path,
        sizeof(path)
    );
    if (parse_status == -3) {
        return http_error(
            MAGIC_HTTP_ERR_UNSUPPORTED_SCHEME,
            "URL must start with http:// or https://"
        );
    }
    if (parse_status != 0) {
        return http_error(MAGIC_HTTP_ERR_INVALID_URL, "invalid URL");
    }
    if (scheme == HTTP_SCHEME_TLS && !magic_tls_available()) {
        return http_error(
            MAGIC_HTTP_ERR_TLS_UNAVAILABLE,
            "TLS not available in this build; rebuild with OpenSSL support to use https:// URLs"
        );
    }

    stream.sock = http_connect_host(host, port, timeout_ms);
    stream.tls = NULL;
    if (stream.sock == MAGIC_SOCK_INVALID) {
        return http_error(MAGIC_HTTP_ERR_CONNECT, "connection failed");
    }

    if (scheme == HTTP_SCHEME_TLS) {
        int tls_err = MAGIC_TLS_OK;
        stream.tls = magic_tls_connect((int)stream.sock, host, &tls_err);
        if (stream.tls == NULL) {
            char detail[128];
            http_stream_close(&stream);
            if (tls_err == MAGIC_TLS_ERR_UNAVAILABLE) {
                return http_error(
                    MAGIC_HTTP_ERR_TLS_UNAVAILABLE,
                    "TLS not available in this build; rebuild with OpenSSL support to use https:// URLs"
                );
            }
            snprintf(
                detail,
                sizeof(detail),
                "TLS handshake failed (backend %s, code %d)",
                magic_tls_backend_name(),
                tls_err
            );
            return http_error(MAGIC_HTTP_ERR_TLS_HANDSHAKE, detail);
        }
    }

    if (body_len > 0) {
        request_len = snprintf(
            request,
            sizeof(request),
            "%s %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\nContent-Length: %zu\r\nContent-Type: text/plain\r\n%s\r\n%s",
            method,
            path,
            host,
            body_len,
            extra_headers,
            safe_body
        );
    } else if (extra_headers[0] != '\0') {
        request_len = snprintf(
            request,
            sizeof(request),
            "%s %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n%s\r\n",
            method,
            path,
            host,
            extra_headers
        );
    } else {
        request_len = snprintf(
            request,
            sizeof(request),
            "%s %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n",
            method,
            path,
            host
        );
    }

    if (request_len < 0 || (size_t)request_len >= sizeof(request)) {
        http_stream_close(&stream);
        return http_error(MAGIC_HTTP_ERR_REQUEST_TOO_LONG, "request too long");
    }

    if (http_stream_write(&stream, request, request_len) != request_len) {
        http_stream_close(&stream);
        return http_error(MAGIC_HTTP_ERR_SEND, "send failed");
    }

    {
        char* response_body = http_read_response(&stream);
        http_stream_close(&stream);
        return response_body;
    }
}

char* __http_get(const char* url) {
    return http_do_request("GET", url, "", "", 0);
}

char* __http_post(const char* url, const char* body) {
    return http_do_request("POST", url, body, "", 0);
}

char* __http_get_ex(const char* url, const char* extra_headers, int timeout_ms) {
    return http_do_request("GET", url, "", extra_headers, timeout_ms);
}

int __http_last_error(void) {
    return g_http_last_error;
}

int __http_last_status(void) {
    return g_http_last_status;
}

int __https_available(void) {
    return magic_tls_available();
}
