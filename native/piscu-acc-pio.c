// SPDX-License-Identifier: GPL-3.0-or-later
/*
 * piscu-acc-pio: scope frames from the ACC socket of an FTDX10 / FTDX101,
 * read by the PIO of a Raspberry Pi 5.
 *
 * The radio is the SPI master: about 25 times a second it pulls CS low and
 * clocks out 4096 bytes at about 2 MHz (mode 2: clock idles high, data is
 * valid on the falling edge, most significant bit first). A PIO state
 * machine in the RP1 chip takes the bits, DMA brings them here.
 *
 *     piscu-acc-pio [-g GPIO]     DATA = GPIO, CS = GPIO+1, CLOCK = GPIO+2
 *     piscu-acc-pio -p            DATA = GPIO 20, CLOCK = GPIO 18, no CS
 *
 * -p is the wiring of a Raspberry Pi 3 or 4, on the pins of their audio port.
 * Without CS a frame starts after the pause between frames: the clock stays
 * high for about 3.5 ms there, and within a frame for only a few microseconds.
 *
 * Writes complete frames to stdout, 4096 bytes each and nothing else;
 * messages go to stderr. Exits when the radio stops sending: PiSCU-LAN starts
 * it again, and it then waits for the radio.
 *
 * Build: gcc -O2 -I/usr/include/piolib -o piscu-acc-pio piscu-acc-pio.c -lpio
 */
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "hardware/pio.h"
#include "pico/stdlib.h"

#define FRAME_WORDS 1024
#define FRAME_BITS (FRAME_WORDS * 32)
/* DMA takes 8 words at a time, so the transfer must be a multiple of that. */
#define STATUS_WORDS 8
#define TRANSFER_WORDS (FRAME_WORDS + STATUS_WORDS)
#define TRANSFER_BYTES (TRANSFER_WORDS * 4)
/* Every frame ends with at least this many zero words; no other part has so many. */
#define TAIL_WORDS 240
#define DEFAULT_GPIO 23

/*
 * The program gives as many words for every frame:
 * when CS rises early the rest of the frame is filled with zeros. The status
 * words after the frame are all ones for a good frame, and for a short one the
 * number of bits that are missing, minus 1.
 *
 * Input pins: 0 = DATA, 1 = CS. The jump pin is CLOCK.
 * tests/test_pio.py runs these very words in a simulator.
 */
static const uint16_t acc_instructions[] = {
    0xe021, /*  0         set  x, 1         ; x = 32768, the bits in a frame   */
    0xa0c1, /*  1         mov  isr, x                                           */
    0x406f, /*  2         in   null, 15                                         */
    0xa026, /*  3         mov  x, isr                                           */
    0xa0c3, /*  4         mov  isr, null    ; also clears the bit counter       */
    0x20a1, /*  5         wait 1 pin 1      ; CS high: never start halfway      */
    0x2021, /*  6         wait 0 pin 1      ; CS low: a frame starts            */
    0x0050, /*  7         jmp  x-- rise     ; always jumps, x = bits left - 1   */
    0xa0e0, /*  8 fall:   mov  osr, pins                                        */
    0x6061, /*  9         out  null, 1                                          */
    0x6041, /* 10         out  y, 1         ; y = CS                            */
    0x0092, /* 11         jmp  y-- short    ; CS high: cut short. If CS was low */
            /*                              ; y is now all ones                 */
    0x00c8, /* 12         jmp  pin fall     ; clock still high                  */
    0x4001, /* 13         in   pins, 1      ; falling edge: take the bit        */
    0x0050, /* 14         jmp  x-- rise                                         */
    0x0015, /* 15         jmp  done                                             */
    0x00c8, /* 16 rise:   jmp  pin fall     ; clock high again                  */
    0x0010, /* 17         jmp  rise                                             */
    0xa041, /* 18 short:  mov  y, x         ; bits missing - 1                  */
    0x4061, /* 19 fill:   in   null, 1      ; fill up the frame                 */
    0x0053, /* 20         jmp  x-- fill                                         */
    0xe027, /* 21 done:   set  x, 7                                             */
    0x4040, /* 22 status: in   y, 32        ; 8 times                           */
    0x0056, /* 23         jmp  x-- status                                       */
};
#define ACC_LENGTH (sizeof(acc_instructions) / sizeof(acc_instructions[0]))

static const pio_program_t acc_program = {
    .instructions = acc_instructions,
    .length = ACC_LENGTH,
    .origin = -1,
};

/*
 * For -p, without CS. A frame starts after the clock has been high for 65536
 * turns of a two-instruction loop: about 0.65 ms at 200 MHz. The status words
 * are always all ones; a frame that a lost clock pulse shifted is known by the
 * zeros it must end with.
 *
 * Input pin 0 = DATA. The jump pin is CLOCK.
 * tests/test_acc_pio.py runs these very words in a simulator.
 */
static const uint16_t gap_instructions[] = {
    0xe021, /*  0 gap:    set  x, 1                                             */
    0xa0c1, /*  1         mov  isr, x                                           */
    0x4070, /*  2         in   null, 16                                         */
    0xa026, /*  3         mov  x, isr       ; x = 65536                         */
    0xa0c3, /*  4         mov  isr, null    ; also clears the bit counter       */
    0x00c7, /*  5 count:  jmp  pin still    ; clock high                        */
    0x0000, /*  6         jmp  gap          ; clock low: no pause, count again  */
    0x0045, /*  7 still:  jmp  x-- count                                        */
    0xe021, /*  8         set  x, 1         ; the pause: a frame comes          */
    0xa0c1, /*  9         mov  isr, x                                           */
    0x406f, /* 10         in   null, 15                                         */
    0xa026, /* 11         mov  x, isr       ; x = 32768, the bits in a frame   */
    0xa0c3, /* 12         mov  isr, null                                        */
    0x004e, /* 13         jmp  x-- fall     ; always jumps, x = bits left - 1   */
    0x00ce, /* 14 fall:   jmp  pin fall     ; clock still high                  */
    0x4001, /* 15         in   pins, 1      ; falling edge: take the bit        */
    0x0052, /* 16         jmp  x-- rise                                         */
    0x0014, /* 17         jmp  done                                             */
    0x00ce, /* 18 rise:   jmp  pin fall     ; clock high again                  */
    0x0012, /* 19         jmp  rise                                             */
    0xa041, /* 20 done:   mov  y, x         ; x ran out, so y = all ones        */
    0xe027, /* 21         set  x, 7                                             */
    0x4040, /* 22 status: in   y, 32        ; 8 times                           */
    0x0056, /* 23         jmp  x-- status                                       */
};
#define GAP_LENGTH (sizeof(gap_instructions) / sizeof(gap_instructions[0]))
#define PCM_DATA 20  /* a Pi 3's or 4's PCM DIN, pin 38 */
#define PCM_CLOCK 18 /* their PCM CLK, pin 12 */

static const pio_program_t gap_program = {
    .instructions = gap_instructions,
    .length = GAP_LENGTH,
    .origin = -1,
};

/* Without CS, a frame is only right if it ends with the zeros that every frame ends with. */
static int ends_right(const uint32_t *words)
{
    for (int i = FRAME_WORDS - TAIL_WORDS; i < FRAME_WORDS; i++)
        if (words[i])
            return 0;
    return 1;
}

static void start(PIO pio, uint sm, uint offset, const pio_sm_config *config)
{
    pio_sm_set_enabled(pio, sm, false);
    pio_sm_init(pio, sm, offset, config); /* also empties the FIFO */
    pio_sm_set_enabled(pio, sm, true);
}

/* Writes a short frame to the log as hex, without the zeros at the end. */
static void show_frame(const uint32_t *words)
{
    static char line[FRAME_WORDS * 8 + 1];
    int used = FRAME_WORDS;

    while (used && !words[used - 1])
        used--;
    for (int i = 0; i < used; i++)
        snprintf(line + i * 8, 9, "%08lx", (unsigned long)words[i]);
    fprintf(stderr, "a short frame: %s\n", used ? line : "only zeros");
}

static int is_good(const uint32_t *status)
{
    for (int i = 0; i < STATUS_WORDS; i++)
        if (status[i] != UINT32_MAX)
            return 0;
    return 1;
}

/*
 * Where a good frame ends in the last two transfers, or 0. On a real Pi 5 the
 * DMA begins with 8 old words, so every transfer holds the end of one frame
 * and most of the next.
 */
static int find_end(const uint32_t *stream)
{
    int zeros = 0;

    for (int i = 0; i <= 2 * TRANSFER_WORDS - STATUS_WORDS; i++) {
        if (i + STATUS_WORDS > TRANSFER_WORDS && zeros >= TAIL_WORDS && is_good(stream + i))
            return i;
        zeros = stream[i] ? 0 : zeros + 1;
    }
    return 0;
}

int main(int argc, char **argv)
{
    static uint32_t stream[2 * TRANSFER_WORDS]; /* the last two transfers */
    uint32_t *const newest = stream + TRANSFER_WORDS;
    int end = 2 * TRANSFER_WORDS - STATUS_WORDS; /* where the status is: in step */
    int first = 1;
    unsigned long good = 0, cut = 0, reported = 0;
    unsigned long fewest = FRAME_BITS, most = 0; /* bits missing in short frames */
    uint gpio = DEFAULT_GPIO;
    int pcm_pins = 0; /* -p: wired as a Pi 3 or 4, without CS */
    unsigned long shifted = 0;

    if (argc == 3 && !strcmp(argv[1], "-g")) {
        gpio = (uint)atoi(argv[2]);
    } else if (argc == 2 && !strcmp(argv[1], "-p")) {
        pcm_pins = 1;
    } else if (argc != 1) {
        fprintf(stderr, "usage: piscu-acc-pio [-g GPIO | -p]\n");
        return 2;
    }
    if (gpio < 2 || gpio + 2 > 27) {
        fprintf(stderr, "GPIO must be 2 to 25\n");
        return 2;
    }

    PIO pio = pio_open(0);
    if (PIO_IS_ERR(pio)) {
        fprintf(stderr, "cannot open /dev/pio0: this needs a Raspberry Pi 5 with up-to-date "
                        "Raspberry Pi OS and firmware, and access to group gpio\n");
        return 1;
    }
    uint sm = (uint)pio_claim_unused_sm(pio, true);
    uint offset = pio_add_program(pio, pcm_pins ? &gap_program : &acc_program);
    uint data = pcm_pins ? PCM_DATA : gpio, clock = pcm_pins ? PCM_CLOCK : gpio + 2;

    if (pcm_pins) {
        pio_gpio_init(pio, data);
        pio_gpio_init(pio, clock);
        gpio_set_input_enabled(data, true);
        gpio_set_input_enabled(clock, true);
        pio_sm_set_consecutive_pindirs(pio, sm, data, 1, false);
        pio_sm_set_consecutive_pindirs(pio, sm, clock, 1, false);
    } else {
        for (uint pin = gpio; pin < gpio + 3; pin++) {
            pio_gpio_init(pio, pin);
            gpio_set_input_enabled(pin, true);
        }
        gpio_pull_up(gpio + 1);
        pio_sm_set_consecutive_pindirs(pio, sm, gpio, 3, false);
    }
    /* With the radio off or unplugged the lines rest as between frames. */
    gpio_pull_down(data);
    gpio_pull_up(clock);

    pio_sm_config config = pio_get_default_sm_config();
    sm_config_set_wrap(&config, offset, offset + (pcm_pins ? GAP_LENGTH : ACC_LENGTH) - 1);
    sm_config_set_in_pins(&config, data);
    sm_config_set_jmp_pin(&config, clock);
    sm_config_set_in_shift(&config, false, true, 32);
    sm_config_set_out_shift(&config, true, false, 32);
    sm_config_set_fifo_join(&config, PIO_FIFO_JOIN_RX);
    sm_config_set_clkdiv(&config, 1);

    /*
     * There are only about 3.5 ms between two frames, and the next read must
     * wait by then. Go before normal programs; without permission it works too,
     * but a busy Pi may lose a frame now and then.
     */
    struct sched_param priority = {.sched_priority = 10};
    if (sched_setscheduler(0, SCHED_FIFO, &priority))
        fprintf(stderr, "no real-time priority\n");

    /*
     * A read that gets no data within a second makes piolib end the program.
     * So look at the FIFO first, and only read once the radio is sending.
     */
    if (pcm_pins)
        fprintf(stderr, "waiting for the radio on GPIO %u (data), %u (clock), without CS\n", data, clock);
    else
        fprintf(stderr, "waiting for the radio on GPIO %u (data), %u (CS), %u (clock)\n", gpio, gpio + 1, gpio + 2);
    start(pio, sm, offset, &config);
    while (pio_sm_is_rx_fifo_empty(pio, sm))
        sleep_ms(100);
    if (pio_sm_config_xfer(pio, sm, PIO_DIR_FROM_SM, TRANSFER_BYTES, 1)) {
        fprintf(stderr, "cannot set up DMA\n");
        return 1;
    }
    start(pio, sm, offset, &config);

    for (;;) {
        int err = pio_sm_xfer_data(pio, sm, PIO_DIR_FROM_SM, TRANSFER_BYTES, newest);
        if (err) {
            fprintf(stderr, "read error %d\n", err);
            return 1;
        }
        int found = is_good(stream + end) ? end : find_end(stream);
        if (found && found != end) {
            fprintf(stderr, "in step after skipping %d words\n", found % TRANSFER_WORDS + STATUS_WORDS);
            end = found;
        }
        uint32_t words[FRAME_WORDS];
        memcpy(words, stream + end - FRAME_WORDS, sizeof(words));
        uint32_t status = stream[end];
        memmove(stream, newest, TRANSFER_BYTES);
        if (first && end - FRAME_WORDS < TRANSFER_WORDS) {
            first = 0; /* began before the first transfer */
            continue;
        }
        first = 0;
        if (found && pcm_pins && !ends_right(words)) {
            if (++shifted % 250 == 1) /* a few at the start are normal */
                fprintf(stderr, "%lu frames out of step: check CLOCK (ACC pin 5) and DATA (ACC pin 4)\n", shifted);
        } else if (found) {
            for (int i = 0; i < FRAME_WORDS; i++)
                words[i] = __builtin_bswap32(words[i]); /* first bit is the top bit */
            if (fwrite(words, 4, FRAME_WORDS, stdout) != FRAME_WORDS || fflush(stdout))
                return 0; /* PiSCU-LAN stopped */
            if (good++ == 0)
                fprintf(stderr, "receiving\n");
        } else {
            unsigned long missing = (unsigned long)status + 1;
            if (missing < fewest)
                fewest = missing;
            if (missing > most)
                most = missing;
            if (++cut == 100) /* once; the first ones may be from switching on */
                show_frame(words);
        }
        if ((good + cut) % 250 == 0 && cut != reported) {
            fprintf(stderr, "%lu good frames, %lu cut short: %lu to %lu of %d clock pulses missing%s\n", good, cut,
                    fewest, most, FRAME_BITS, fewest == FRAME_BITS ? ", check CLOCK (ACC pin 5)" : "");
            reported = cut;
            fewest = FRAME_BITS;
            most = 0;
        }
    }
}
