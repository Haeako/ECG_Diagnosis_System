#ifndef __RING_BUFFER_H__
#define __RING_BUFFER_H__

#include <stdbool.h>
#include "freertos/ringbuf.h"

extern RingbufHandle_t sd_buf_handle;

/* Leave heap headroom for SD and BLE runtime allocations on ESP32. */
#define ECG_SD_RINGBUFFER_BYTES (16U * 1024U)

bool ring_buffer_init(void);

#endif
