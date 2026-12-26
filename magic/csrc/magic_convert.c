/*
 * Magic runtime: int64/float64 string conversion helpers.
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>

char* __int64_to_str(int64_t value) {
    char stack[32];
    int n = snprintf(stack, sizeof(stack), "%lld", (long long)value);
    char* out;
    if (n < 0) {
        return NULL;
    }
    out = (char*)malloc((size_t)n + 1);
    if (out == NULL) {
        return NULL;
    }
    memcpy(out, stack, (size_t)n + 1);
    return out;
}

int64_t __str_to_int64(const char* text) {
    char* end = NULL;
    long long value;
    if (text == NULL) {
        return 0;
    }
    value = strtoll(text, &end, 10);
    (void)end;
    return (int64_t)value;
}

char* __float64_to_str(double value) {
    char stack[64];
    int n = snprintf(stack, sizeof(stack), "%.17g", value);
    char* out;
    if (n < 0) {
        return NULL;
    }
    out = (char*)malloc((size_t)n + 1);
    if (out == NULL) {
        return NULL;
    }
    memcpy(out, stack, (size_t)n + 1);
    return out;
}

double __str_to_float64(const char* text) {
    char* end = NULL;
    double value;
    if (text == NULL) {
        return 0.0;
    }
    value = strtod(text, &end);
    (void)end;
    return value;
}
