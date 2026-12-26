/*
 * Magic runtime: optional TLS client seam.
 *
 * This header is intentionally header-only and declares everything `static`
 * so that enabling TLS does not require registering an extra translation unit
 * in the build backend.
 *
 * Enable by compiling the including translation unit with -DMAGIC_TLS_OPENSSL
 * plus OpenSSL include/link flags, e.g.
 *
 *     gcc -c magic_http.c -DMAGIC_TLS_OPENSSL -I<openssl>/include \
 *         -L<openssl>/lib -l:libssl.lib -l:libcrypto.lib
 *
 * Without the flag every entry point reports unavailability, so callers must
 * surface an explicit "TLS not available in this build" diagnostic rather than
 * silently degrading to plaintext.
 *
 * Environment overrides (OpenSSL backend only):
 *   MAGIC_TLS_CA_FILE  PEM bundle used for peer verification
 *   MAGIC_TLS_CA_DIR   OpenSSL-hashed CA directory
 *   MAGIC_TLS_INSECURE set to 1 to disable peer/hostname verification
 */

#ifndef MAGIC_TLS_H
#define MAGIC_TLS_H

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MAGIC_TLS_OK 0
#define MAGIC_TLS_ERR_UNAVAILABLE 1
#define MAGIC_TLS_ERR_CONTEXT 2
#define MAGIC_TLS_ERR_HANDSHAKE 3
#define MAGIC_TLS_ERR_MEMORY 4

typedef struct MagicTlsConn MagicTlsConn;

#ifdef MAGIC_TLS_OPENSSL

#include <openssl/err.h>
#include <openssl/ssl.h>
#include <openssl/x509v3.h>

struct MagicTlsConn {
    SSL_CTX* ctx;
    SSL* ssl;
};

static int magic_tls_available(void) {
    return 1;
}

static const char* magic_tls_backend_name(void) {
    return "openssl";
}

static int magic_tls_env_flag(const char* name) {
    const char* value = getenv(name);
    return value != NULL && value[0] == '1' && value[1] == '\0';
}

/* SNI must carry a DNS name, never an address literal (RFC 6066 3). */
static int magic_tls_host_is_address(const char* host) {
    const char* cursor;
    int has_digit_only = 1;
    if (host == NULL || host[0] == '\0') {
        return 0;
    }
    if (strchr(host, ':') != NULL) {
        return 1;
    }
    for (cursor = host; *cursor != '\0'; ++cursor) {
        if ((*cursor < '0' || *cursor > '9') && *cursor != '.') {
            has_digit_only = 0;
            break;
        }
    }
    return has_digit_only;
}

static void magic_tls_free(MagicTlsConn* conn) {
    if (conn == NULL) {
        return;
    }
    if (conn->ssl != NULL) {
        SSL_free(conn->ssl);
    }
    if (conn->ctx != NULL) {
        SSL_CTX_free(conn->ctx);
    }
    free(conn);
}

static int magic_tls_configure_trust(SSL_CTX* ctx) {
    const char* ca_file = getenv("MAGIC_TLS_CA_FILE");
    const char* ca_dir = getenv("MAGIC_TLS_CA_DIR");
    if ((ca_file != NULL && ca_file[0] != '\0') || (ca_dir != NULL && ca_dir[0] != '\0')) {
        return SSL_CTX_load_verify_locations(
            ctx,
            (ca_file != NULL && ca_file[0] != '\0') ? ca_file : NULL,
            (ca_dir != NULL && ca_dir[0] != '\0') ? ca_dir : NULL
        );
    }
    return SSL_CTX_set_default_verify_paths(ctx);
}

static MagicTlsConn* magic_tls_connect(int fd, const char* host, int* err_out) {
    MagicTlsConn* conn;
    int insecure = magic_tls_env_flag("MAGIC_TLS_INSECURE");

    if (err_out != NULL) {
        *err_out = MAGIC_TLS_OK;
    }
    conn = (MagicTlsConn*)calloc(1, sizeof(MagicTlsConn));
    if (conn == NULL) {
        if (err_out != NULL) {
            *err_out = MAGIC_TLS_ERR_MEMORY;
        }
        return NULL;
    }

    if (OPENSSL_init_ssl(OPENSSL_INIT_LOAD_SSL_STRINGS | OPENSSL_INIT_LOAD_CRYPTO_STRINGS, NULL) != 1) {
        magic_tls_free(conn);
        if (err_out != NULL) {
            *err_out = MAGIC_TLS_ERR_CONTEXT;
        }
        return NULL;
    }

    conn->ctx = SSL_CTX_new(TLS_client_method());
    if (conn->ctx == NULL) {
        magic_tls_free(conn);
        if (err_out != NULL) {
            *err_out = MAGIC_TLS_ERR_CONTEXT;
        }
        return NULL;
    }
    SSL_CTX_set_min_proto_version(conn->ctx, TLS1_2_VERSION);
    if (insecure) {
        SSL_CTX_set_verify(conn->ctx, SSL_VERIFY_NONE, NULL);
    } else {
        (void)magic_tls_configure_trust(conn->ctx);
        SSL_CTX_set_verify(conn->ctx, SSL_VERIFY_PEER, NULL);
    }

    conn->ssl = SSL_new(conn->ctx);
    if (conn->ssl == NULL) {
        magic_tls_free(conn);
        if (err_out != NULL) {
            *err_out = MAGIC_TLS_ERR_CONTEXT;
        }
        return NULL;
    }
    if (SSL_set_fd(conn->ssl, fd) != 1) {
        magic_tls_free(conn);
        if (err_out != NULL) {
            *err_out = MAGIC_TLS_ERR_CONTEXT;
        }
        return NULL;
    }

    if (host != NULL && host[0] != '\0') {
        X509_VERIFY_PARAM* param = SSL_get0_param(conn->ssl);
        if (magic_tls_host_is_address(host)) {
            if (!insecure && param != NULL) {
                (void)X509_VERIFY_PARAM_set1_ip_asc(param, host);
            }
        } else {
            (void)SSL_set_tlsext_host_name(conn->ssl, host);
            if (!insecure && param != NULL) {
                X509_VERIFY_PARAM_set_hostflags(param, X509_CHECK_FLAG_NO_PARTIAL_WILDCARDS);
                (void)X509_VERIFY_PARAM_set1_host(param, host, 0);
            }
        }
    }

    if (SSL_connect(conn->ssl) != 1) {
        magic_tls_free(conn);
        if (err_out != NULL) {
            *err_out = MAGIC_TLS_ERR_HANDSHAKE;
        }
        return NULL;
    }
    return conn;
}

static int magic_tls_write(MagicTlsConn* conn, const char* data, int len) {
    int sent_total = 0;
    if (conn == NULL || conn->ssl == NULL || data == NULL) {
        return -1;
    }
    while (sent_total < len) {
        int n = SSL_write(conn->ssl, data + sent_total, len - sent_total);
        if (n > 0) {
            sent_total += n;
            continue;
        }
        /* The underlying socket is blocking, so WANT_READ/WANT_WRITE here only
           happens on renegotiation or a socket timeout; both are fatal for a
           one-shot request. */
        return -1;
    }
    return sent_total;
}

static int magic_tls_read(MagicTlsConn* conn, char* out, int len) {
    int n;
    if (conn == NULL || conn->ssl == NULL || out == NULL || len <= 0) {
        return -1;
    }
    n = SSL_read(conn->ssl, out, len);
    if (n > 0) {
        return n;
    }
    switch (SSL_get_error(conn->ssl, n)) {
        case SSL_ERROR_ZERO_RETURN:
            return 0;
        case SSL_ERROR_SYSCALL:
            /* Many servers close the TCP connection without a close_notify. */
            return 0;
        default:
            return -1;
    }
}

static void magic_tls_close(MagicTlsConn* conn) {
    if (conn == NULL) {
        return;
    }
    if (conn->ssl != NULL) {
        (void)SSL_shutdown(conn->ssl);
    }
    magic_tls_free(conn);
}

#else /* !MAGIC_TLS_OPENSSL */

struct MagicTlsConn {
    int unused;
};

static int magic_tls_available(void) {
    return 0;
}

static const char* magic_tls_backend_name(void) {
    return "none";
}

static MagicTlsConn* magic_tls_connect(int fd, const char* host, int* err_out) {
    (void)fd;
    (void)host;
    if (err_out != NULL) {
        *err_out = MAGIC_TLS_ERR_UNAVAILABLE;
    }
    return NULL;
}

static int magic_tls_write(MagicTlsConn* conn, const char* data, int len) {
    (void)conn;
    (void)data;
    (void)len;
    return -1;
}

static int magic_tls_read(MagicTlsConn* conn, char* out, int len) {
    (void)conn;
    (void)out;
    (void)len;
    return -1;
}

static void magic_tls_close(MagicTlsConn* conn) {
    (void)conn;
}

#endif /* MAGIC_TLS_OPENSSL */

#endif /* MAGIC_TLS_H */
