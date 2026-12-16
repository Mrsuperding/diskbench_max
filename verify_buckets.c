#include <stdio.h>
#define FIO_IO_U_PLAT_BITS 6
#define FIO_IO_U_PLAT_GROUP_NR 29
static unsigned long long plat_idx_to_val(unsigned int idx) {
    unsigned int error_bits, k;
    unsigned long long base;
    if (idx == 0) return 0;
    if (idx < (1 << FIO_IO_U_PLAT_BITS)) return idx;
    error_bits = (idx >> FIO_IO_U_PLAT_BITS) - 1;
    base = ((unsigned long long)1) << (error_bits + FIO_IO_U_PLAT_BITS);
    k = idx & ((1 << FIO_IO_U_PLAT_BITS) - 1);
    return base + ((unsigned long long)k) * (1 << error_bits);
}
int main() {
    int cs[] = {0, 3};
    int ci, c, i, shift, total, factor;
    for (ci = 0; ci < 2; ci++) {
        c = cs[ci];
        shift = FIO_IO_U_PLAT_BITS - c;
        total = FIO_IO_U_PLAT_GROUP_NR * (1 << shift);
        factor = 1 << c;
        for (i = 0; i < total; i++) {
            if (i < 20 || i == 118 || i == 120 || i == 140 || i >= total - 3) {
                unsigned long long low = plat_idx_to_val(i * factor);
                unsigned long long high = plat_idx_to_val((i + 1) * factor);
                printf(%d,%d,%llu,%llun, c, i, low, high);
            }
        }
    }
    return 0;
}
