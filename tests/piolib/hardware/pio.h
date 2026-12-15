/* Stand-in for Raspberry Pi's piolib, to run the helper without a Pi: the DMA
 * transfers come from the file in PISCU_TEST_DMA. See test_acc_pio.py. */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif
typedef unsigned uint;
typedef FILE *PIO;
typedef struct { int unused; } pio_sm_config;
typedef struct { const uint16_t *instructions; uint8_t length; int8_t origin; } pio_program_t;
enum { PIO_DIR_FROM_SM, PIO_FIFO_JOIN_RX };
#define PIO_IS_ERR(pio) (!(pio))
static inline PIO pio_open(int i)
{
    (void)i;
#ifdef _WIN32
    _setmode(1, _O_BINARY);
#endif
    return fopen(getenv("PISCU_TEST_DMA"), "rb");
}
static inline int pio_sm_xfer_data(PIO pio, uint sm, uint dir, uint bytes, void *to)
{
    (void)sm, (void)dir;
    return fread(to, 1, bytes, pio) == bytes ? 0 : -1;
}
#define pio_claim_unused_sm(pio, required) 0
#define pio_add_program(pio, program) ((void)(program), 0)
#define pio_get_default_sm_config() ((pio_sm_config){0})
#define pio_sm_is_rx_fifo_empty(pio, sm) false
#define pio_sm_config_xfer(pio, sm, dir, bytes, count) 0
#define pio_sm_set_enabled(pio, sm, on) ((void)0)
#define pio_sm_init(pio, sm, offset, config) ((void)(offset), (void)(config))
#define pio_gpio_init(pio, pin) ((void)0)
#define gpio_set_input_enabled(pin, on) ((void)0)
#define gpio_pull_down(pin) ((void)0)
#define gpio_pull_up(pin) ((void)0)
#define pio_sm_set_consecutive_pindirs(pio, sm, pin, n, out) ((void)0)
#define sm_config_set_wrap(c, a, b) ((void)0)
#define sm_config_set_in_pins(c, pin) ((void)0)
#define sm_config_set_jmp_pin(c, pin) ((void)0)
#define sm_config_set_in_shift(c, right, push, n) ((void)0)
#define sm_config_set_out_shift(c, right, pull, n) ((void)0)
#define sm_config_set_fifo_join(c, join) ((void)0)
#define sm_config_set_clkdiv(c, div) ((void)0)
