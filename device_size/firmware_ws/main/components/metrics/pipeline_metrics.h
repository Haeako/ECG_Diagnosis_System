#ifndef PIPELINE_METRICS_H
#define PIPELINE_METRICS_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
typedef enum { METRICS_TASK_STATE, METRICS_TASK_ECG, METRICS_TASK_SD,
               METRICS_TASK_BLE, METRICS_TASK_COUNT } metrics_task_id_t;
typedef struct {
    uint64_t notify_overruns, sd_drops, ble_drops;
} pipeline_deadlines_t;

#ifndef PIPELINE_METRICS_ENABLED
#define PIPELINE_METRICS_ENABLED 0
#endif

#if PIPELINE_METRICS_ENABLED
void pipeline_metrics_set_period_us(uint32_t period_us);
pipeline_deadlines_t pipeline_metrics_deadlines(void);
void pipeline_metrics_init(void);
void pipeline_metrics_start_session(void);
void pipeline_metrics_stop_session(void);
void pipeline_metrics_register_task(metrics_task_id_t id, TaskHandle_t handle);
void pipeline_metrics_timer_isr(uint64_t timer_count, bool notification_sent);
uint64_t pipeline_metrics_last_isr_us(void);
void pipeline_metrics_sample_begin(uint64_t task_start_us, uint64_t isr_us);
void pipeline_metrics_sample_end(uint32_t elapsed_us);
void pipeline_metrics_sd_write(uint32_t elapsed_us, size_t bytes, bool success);
void pipeline_metrics_sd_queue(size_t used_bytes, size_t capacity_bytes);
void pipeline_metrics_ble_queue(UBaseType_t waiting, UBaseType_t capacity);
void pipeline_metrics_sd_drop(void);
void pipeline_metrics_ble_drop(void);
#else
/* Disabled calls do not evaluate arguments or add runtime work. */
#define pipeline_metrics_init(...) ((void)0)
#define pipeline_metrics_start_session(...) ((void)0)
#define pipeline_metrics_stop_session(...) ((void)0)
#define pipeline_metrics_register_task(...) ((void)0)
#define pipeline_metrics_timer_isr(...) ((void)0)
#define pipeline_metrics_last_isr_us() UINT64_C(0)
#define pipeline_metrics_set_period_us(...) ((void)0)
#define pipeline_metrics_deadlines() ((pipeline_deadlines_t){0})
#define pipeline_metrics_sample_begin(...) ((void)0)
#define pipeline_metrics_sample_end(...) ((void)0)
#define pipeline_metrics_sd_write(...) ((void)0)
#define pipeline_metrics_sd_queue(...) ((void)0)
#define pipeline_metrics_ble_queue(...) ((void)0)
#define pipeline_metrics_sd_drop(...) ((void)0)
#define pipeline_metrics_ble_drop(...) ((void)0)
#endif
#endif
