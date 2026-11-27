#include "ring_buffer.h"
#include <stdbool.h>
#include <stdio.h>

RingbufHandle_t sd_buf_handle = NULL;

bool ring_buffer_init(void) {
    if (sd_buf_handle != NULL) {
        return true;
    }

    sd_buf_handle = xRingbufferCreate(ECG_SD_RINGBUFFER_BYTES, RINGBUF_TYPE_NOSPLIT);

    if (sd_buf_handle == NULL) {
        return false;
    }

    return true;
}
