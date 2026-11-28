#include "sleep.h"
#include <stddef.h>
void usleep(unsigned long usec)
{
    volatile unsigned long i;
    for (i = 0; i < usec * 200UL; i++) { __asm__ volatile("nop"); }
}
void *memcpy(void *dst, const void *src, size_t n)
{
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    while (n--) *d++ = *s++;
    return dst;
}
void *memset(void *dst, int c, size_t n)
{
    unsigned char *d = (unsigned char *)dst;
    while (n--) *d++ = (unsigned char)c;
    return dst;
}
