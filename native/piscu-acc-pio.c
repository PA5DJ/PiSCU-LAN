// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * piscu-acc-pio: the scope bits from the ACC socket of an FTDX10 / FTDX101,
 * read by the PIO of a Raspberry Pi 5.
 *
 * The radio is the SPI master: about 25 times a second it clocks out a frame
 * of 4096 bytes at about 2 MHz (data valid on the falling edge, most
 * significant bit first). The wiring is the same as on a Pi 3 or 4, the pins
 * of their audio port, without CS:
 *
 *     CLOCK  GPIO 18, pin 12
 *     DATA   GPIO 20, pin 38
 *
 * A PIO state machine in the RP1 chip takes a bit on every falling edge of
 * the clock, DMA brings them here, and they go to stdout as they came, the
 * first bit in the top bit of the first byte. Messages go to stderr.
 * PiSCU-LAN finds the frames in the bits, as on a Pi 3 or 4
 * (scope/acc_pcm.py): each ends with 994 zero bytes.
 *
 * Exits when the radio stops sending: PiSCU-LAN starts it again, and it then
 * waits for the radio.
 *
 * Build: gcc -O2 -I/usr/include/piolib -o piscu-acc-pio piscu-acc-pio.c -lpio
 */
#include <sched.h>
#include <stdint.h>
#include <stdio.h>

#include "hardware/pio.h"
#include "pico/stdlib.h"

#define DATA_GPIO 20  /* a Pi 3's or 4's PCM DIN, pin 38 */
#define CLOCK_GPIO 18 /* their PCM CLK, pin 12 */
/* DMA takes 8 words at a time, so a transfer must be a multiple of that. */
#define TRANSFER_WORDS 1032
#define TRANSFER_BYTES (TRANSFER_WORDS * 4)

/*
 * Input pin 0 = DATA. The jump pin is CLOCK.
 * tests/test_acc_pio.py runs these very words in a simulator.
 */
static const uint16_t stream_instructions[] = {
    0x00c2, /*  0 rise:   jmp  pin fall     ; wait until the clock is high      */
    0x0000, /*  1         jmp  rise                                             */
    0x00c2, /*  2 fall:   jmp  pin fall     ; clock high: wait for it to drop   */
    0x4001, /*  3         in   pins, 1      ; falling edge: take the bit        */
};
#define STREAM_LENGTH (sizeof(stream_instructions) / sizeof(stream_instructions[0]))

static const pio_program_t stream_program = {
    .instructions = stream_instructions,
    .length = STREAM_LENGTH,
    .origin = -1,
};

static void start(PIO pio, uint sm, uint offset, const pio_sm_config *config)
{
    pio_sm_set_enabled(pio, sm, false);
    pio_sm_init(pio, sm, offset, config); /* also empties the FIFO */
    pio_sm_set_enabled(pio, sm, true);
}

int main(int argc, char **argv)
{
    static uint32_t words[TRANSFER_WORDS];

    (void)argv;
    if (argc != 1) {
        fprintf(stderr, "usage: piscu-acc-pio\n");
        return 2;
    }

    PIO pio = pio_open(0);
    if (PIO_IS_ERR(pio)) {
        fprintf(stderr, "cannot open /dev/pio0: this needs a Raspberry Pi 5 with up-to-date "
                        "Raspberry Pi OS and firmware, and access to group gpio\n");
        return 1;
    }
    uint sm = (uint)pio_claim_unused_sm(pio, true);
    uint offset = pio_add_program(pio, &stream_program);

    pio_gpio_init(pio, DATA_GPIO);
    pio_gpio_init(pio, CLOCK_GPIO);
    gpio_set_input_enabled(DATA_GPIO, true);
    gpio_set_input_enabled(CLOCK_GPIO, true);
    pio_sm_set_consecutive_pindirs(pio, sm, DATA_GPIO, 1, false);
    pio_sm_set_consecutive_pindirs(pio, sm, CLOCK_GPIO, 1, false);
    /* With the radio off or unplugged: no clock, so no bits. */
    gpio_pull_down(DATA_GPIO);
    gpio_pull_up(CLOCK_GPIO);

    pio_sm_config config = pio_get_default_sm_config();
    sm_config_set_wrap(&config, offset, offset + STREAM_LENGTH - 1);
    sm_config_set_in_pins(&config, DATA_GPIO);
    sm_config_set_jmp_pin(&config, CLOCK_GPIO);
    sm_config_set_in_shift(&config, false, true, 32); /* first bit on top, a word every 32 */
    sm_config_set_fifo_join(&config, PIO_FIFO_JOIN_RX);
    sm_config_set_clkdiv(&config, 1);

    /* Go before normal programs; without permission it works too. */
    struct sched_param priority = {.sched_priority = 10};
    if (sched_setscheduler(0, SCHED_FIFO, &priority))
        fprintf(stderr, "no real-time priority\n");

    /*
     * A read that gets no data within a second makes piolib end the program.
     * So look at the FIFO first, and only read once the radio is sending.
     */
    fprintf(stderr, "waiting for the radio on GPIO %u (data), %u (clock)\n", DATA_GPIO, CLOCK_GPIO);
    start(pio, sm, offset, &config);
    while (pio_sm_is_rx_fifo_empty(pio, sm))
        sleep_ms(100);
    if (pio_sm_config_xfer(pio, sm, PIO_DIR_FROM_SM, TRANSFER_BYTES, 1)) {
        fprintf(stderr, "cannot set up DMA\n");
        return 1;
    }
    start(pio, sm, offset, &config);

    for (int first = 1;; first = 0) {
        int err = pio_sm_xfer_data(pio, sm, PIO_DIR_FROM_SM, TRANSFER_BYTES, words);
        if (err) {
            fprintf(stderr, "read error %d\n", err);
            return 1;
        }
        for (int i = 0; i < TRANSFER_WORDS; i++)
            words[i] = __builtin_bswap32(words[i]); /* the first bit in the first byte */
        if (fwrite(words, 4, TRANSFER_WORDS, stdout) != TRANSFER_WORDS || fflush(stdout))
            return 0; /* PiSCU-LAN stopped */
        if (first)
            fprintf(stderr, "receiving\n");
    }
}
