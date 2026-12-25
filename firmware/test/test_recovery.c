#include <assert.h>
#include <stdint.h>
#include <stdio.h>

#define BOOT_FLAG_ADDR 0x0801FC00u
static const uint8_t MAGIC[8] = {1};
static unsigned BKP_DR2, crash_count, prev_stage, marker;
static int app_valid, armed, erases, writes, erase_errors, write_errors, corrupt;
static void stage(unsigned s) { marker = s; }
static int flag_page_is(const uint8_t *p) { return p == MAGIC ? armed : app_valid; }
static int erase_page(unsigned addr)
{
    assert(addr == BOOT_FLAG_ADDR);
    if (++erases <= erase_errors) return -1;
    app_valid = 0;
    return 0;
}
static int program(unsigned addr, const uint8_t *p, unsigned len)
{
    assert(addr == BOOT_FLAG_ADDR && p == MAGIC && len == 8);
    if (++writes <= write_errors) return -1;
    armed = !corrupt;
    return 0;
}

#include "../platform/stm32f1/recovery.h"

int main(void)
{
    for (erase_errors = 0; erase_errors <= 2; ++erase_errors)
        for (write_errors = 0; write_errors <= 2; ++write_errors)
            for (corrupt = 0; corrupt <= 1; ++corrupt) {
                app_valid = 1;
                armed = erases = writes = prev_stage = 0;
                BKP_DR2 = crash_count = 3;
                prepare_dfu();
                assert(!BKP_DR2 && !crash_count);
                assert(armed == (!corrupt && erase_errors + write_errors < 2));
                assert(marker == (app_valid ? DFU_RETRY : DFU_ENTRY));
                assert(erases <= 2 && writes <= erases);
                int before = erases, already_armed = armed;
                prev_stage = marker;
                prepare_dfu();
                assert(marker == DFU_ENTRY);
                if (already_armed) assert(erases == before);
            }
    /* A permanently protected page must not create an endless retry loop. */
    app_valid = 1;
    armed = erases = writes = prev_stage = 0;
    erase_errors = 100;
    prepare_dfu();
    assert(marker == DFU_RETRY && erases == 2);
    prev_stage = marker;
    prepare_dfu();
    assert(marker == DFU_ENTRY && erases == 4 && writes == 0);
    puts("test_recovery: all passed");
}
