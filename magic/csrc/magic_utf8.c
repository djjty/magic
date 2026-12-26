#include <stdint.h>

/* UTF-8 codepoint helpers (Gen1 grapheme MVP: codepoint index, not UAX #29 clusters). */

static int utf8_advance(const char** p) {
    const unsigned char* s = (const unsigned char*)(*p);
    if (*s == 0) {
        return 0;
    }
    if (s[0] < 0x80) {
        *p += 1;
        return (int)s[0];
    }
    if ((s[0] & 0xE0) == 0xC0 && (s[1] & 0xC0) == 0x80) {
        int cp = ((int)(s[0] & 0x1F) << 6) | (int)(s[1] & 0x3F);
        *p += 2;
        return cp;
    }
    if ((s[0] & 0xF0) == 0xE0 && (s[1] & 0xC0) == 0x80 && (s[2] & 0xC0) == 0x80) {
        int cp = ((int)(s[0] & 0x0F) << 12) | ((int)(s[1] & 0x3F) << 6) | (int)(s[2] & 0x3F);
        *p += 3;
        return cp;
    }
    if ((s[0] & 0xF8) == 0xF0 && (s[1] & 0xC0) == 0x80 && (s[2] & 0xC0) == 0x80 && (s[3] & 0xC0) == 0x80) {
        int cp = ((int)(s[0] & 0x07) << 18) | ((int)(s[1] & 0x3F) << 12)
               | ((int)(s[2] & 0x3F) << 6) | (int)(s[3] & 0x3F);
        *p += 4;
        return cp;
    }
    *p += 1;
    return (int)s[0];
}

int __grapheme_len(const char* s) {
    const char* p;
    int count;
    if (s == 0) {
        return 0;
    }
    p = s;
    count = 0;
    while (*p != 0) {
        if (utf8_advance(&p) == 0) {
            break;
        }
        count += 1;
    }
    return count;
}

int __grapheme_at(const char* s, int index) {
    const char* p;
    int i;
    if (s == 0 || index < 0) {
        return 0;
    }
    p = s;
    i = 0;
    while (*p != 0 && i <= index) {
        int cp = utf8_advance(&p);
        if (cp == 0) {
            return 0;
        }
        if (i == index) {
            return cp;
        }
        i += 1;
    }
    return 0;
}
