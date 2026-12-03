#include "app_recovery.h"

#include "esp_heap_caps.h"
#include "esp_log.h"

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "APP_RECOVERY";

bool app_recovery_health_check(gpio_num_t sd_detect_pin, int present_level,
                               size_t minimum_free_heap, UBaseType_t minimum_stack_words,
                               const char *context)
{
    if (!heap_caps_check_integrity_all(false)) {
        ESP_LOGE(TAG, "Health[%s]: heap integrity failed", context);
        return false;
    }
    size_t free_heap = esp_get_free_heap_size();
    if (free_heap < minimum_free_heap) {
        ESP_LOGE(TAG, "Health[%s]: low heap: free=%u required=%u minimum=%u largest_8bit=%u",
                 context, (unsigned)free_heap, (unsigned)minimum_free_heap,
                 (unsigned)esp_get_minimum_free_heap_size(),
                 (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_8BIT));
        return false;
    }
    UBaseType_t stack_free = uxTaskGetStackHighWaterMark(NULL);
    if (stack_free < minimum_stack_words) {
        ESP_LOGE(TAG, "Health[%s]: low state task stack: minimum_free=%u required=%u bytes",
                 context, (unsigned)stack_free, (unsigned)minimum_stack_words);
        return false;
    }
    return gpio_get_level(sd_detect_pin) == present_level;
}

bool app_recovery_event_requires_reset(uint32_t pipeline_events)
{
    const uint32_t reset_events = APP_RECOVERY_PIPELINE_EVENT_BIT(ECG_PIPELINE_EVENT_SD_FAULT)
        | APP_RECOVERY_PIPELINE_EVENT_BIT(ECG_PIPELINE_EVENT_ADC_FAULT)
        | APP_RECOVERY_PIPELINE_EVENT_BIT(ECG_PIPELINE_EVENT_BUFFER_FAULT)
        | APP_RECOVERY_PIPELINE_EVENT_BIT(ECG_PIPELINE_EVENT_TASK_FAULT);
    return (pipeline_events & reset_events) != 0U;
}

ecg_pipeline_event_t app_recovery_event_from_notifications(uint32_t pipeline_events)
{
    if (pipeline_events & APP_RECOVERY_PIPELINE_EVENT_BIT(ECG_PIPELINE_EVENT_SD_FAULT)) {
        return ECG_PIPELINE_EVENT_SD_FAULT;
    }
    if (pipeline_events & APP_RECOVERY_PIPELINE_EVENT_BIT(ECG_PIPELINE_EVENT_ADC_FAULT)) {
        return ECG_PIPELINE_EVENT_ADC_FAULT;
    }
    if (pipeline_events & APP_RECOVERY_PIPELINE_EVENT_BIT(ECG_PIPELINE_EVENT_BUFFER_FAULT)) {
        return ECG_PIPELINE_EVENT_BUFFER_FAULT;
    }
    if (pipeline_events & APP_RECOVERY_PIPELINE_EVENT_BIT(ECG_PIPELINE_EVENT_TASK_FAULT)) {
        return ECG_PIPELINE_EVENT_TASK_FAULT;
    }
    return ECG_PIPELINE_EVENT_BLE_FAULT;
}
