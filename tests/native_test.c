/* GPL-3.0-or-later. Verify official sample layout at our adapter boundary. */
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include "slogic.h"

typedef struct { uint8_t bytes[64]; size_t n; uint64_t trigger; } samples;
static int save(void *user, const uint8_t *data, size_t n, unsigned unit)
{
    samples *s = user;
    assert(s->n + n * unit <= sizeof(s->bytes));
    memcpy(s->bytes + s->n, data, n * unit); s->n += n * unit;
    return 0;
}
static void fired(void *user, uint64_t n) { ((samples *)user)->trigger = n; }

int main(void)
{
    const slogic_model *m = slogic_model_for_pid(SLOGIC_PID_16U3);
    assert(m && m->physical_channels == 16 && m->first_drop_bytes == 4);
    assert(slogic_max_rate(m, 4) == 800000000);
    assert(slogic_max_rate(m, 8) == 400000000);
    assert(slogic_max_rate(m, 16) == 200000000);
    assert(!slogic_max_rate(m, 2));
    assert(!slogic_pick_rate(m, 16, SLOGIC_LINK_SUPER, 400000000, 1));
    assert(!slogic_pick_rate(m, 4, SLOGIC_LINK_SUPER, 12345678, 1));
    assert(slogic_link_max_rate(m, 16, SLOGIC_LINK_HIGH) < 200000000);

    samples s = {0};
    slogic_sink sink = {&s, save, fired};
    slogic_acc acc;
    /* Four startup bytes may span transfer boundaries. Nibble packing is LSB-first. */
    assert(slogic_acc_init(&acc, 4, 5, NULL, 0, 4, &sink) == SLOGIC_OK);
    uint8_t a[] = {0xff, 0xff};
    uint8_t b[] = {0xff, 0xff, 0x21, 0x43, 0xf5};
    assert(slogic_acc_feed(&acc, a, sizeof(a)) == SLOGIC_ACC_MORE);
    assert(slogic_acc_feed(&acc, b, sizeof(b)) == SLOGIC_ACC_DONE);
    const uint8_t expected[] = {1, 2, 3, 4, 5};
    assert(s.n == 5 && !memcmp(s.bytes, expected, 5));
    slogic_acc_free(&acc);

    memset(&s, 0, sizeof(s));
    assert(slogic_acc_init(&acc, 16, 2, NULL, 0, 0, &sink) == SLOGIC_OK);
    uint8_t c[] = {0x01};
    uint8_t d[] = {0x80, 0x02, 0x40};
    assert(slogic_acc_feed(&acc, c, 1) == SLOGIC_ACC_MORE);
    assert(slogic_acc_feed(&acc, d, 3) == SLOGIC_ACC_DONE);
    const uint8_t words[] = {1, 0x80, 2, 0x40};
    assert(s.n == 4 && !memcmp(s.bytes, words, 4));
    slogic_acc_free(&acc);

    memset(&s, 0, sizeof(s));
    slogic_trigger_spec trigger = {{0}};
    trigger.match[0] = SLOGIC_TRIG_RISING;
    assert(slogic_acc_init(&acc, 8, 4, &trigger, 2, 0, &sink) == SLOGIC_OK);
    uint8_t e[] = {0, 0, 0, 1, 1, 0};
    assert(slogic_acc_feed(&acc, e, sizeof(e)) == SLOGIC_ACC_DONE);
    const uint8_t trig_samples[] = {0, 0, 1, 1};
    assert(s.n == 4 && s.trigger == 2 && !memcmp(s.bytes, trig_samples, 4));
    slogic_acc_free(&acc);
    return 0;
}
