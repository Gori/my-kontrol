/* Included after the flash primitives, also exercised with host fakes. */
#pragma once

#define DFU_RETRY 0xB1
#define DFU_ENTRY 0xB0

static const uint8_t APP_VALID[8] = {0x59, 0x95, 0x3A, 0xA3, 0x55, 0x5A, 0xA5, 0xAA};

static int write_dfu_flag(void)
{
    for (int attempt = 0; attempt < 2; ++attempt) {
        if (flag_page_is(MAGIC))
            return 1;
        if (erase_page(BOOT_FLAG_ADDR) != 0)
            continue;
        if (program(BOOT_FLAG_ADDR, MAGIC, sizeof MAGIC) == 0 && flag_page_is(MAGIC))
            return 1;
    }
    return flag_page_is(MAGIC);
}

static void prepare_dfu(void)
{
    /* Consume the failure count on every path, including HardFault.
       Queue one more attempt only if APP_VALID survived. An invalid page
       can already send the board to DFU, so a retry marker there could
       force another update after a successful download. */
    stage(DFU_ENTRY);
    BKP_DR2 = 0;
    crash_count = 0;
    if (!write_dfu_flag() && prev_stage != DFU_RETRY && flag_page_is(APP_VALID))
        stage(DFU_RETRY);
}
