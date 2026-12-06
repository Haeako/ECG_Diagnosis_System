#include <stddef.h>
#include <stdint.h>
#include "driver/dac_oneshot.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"

static const char *TAG = "playback_dac";
// Mean test means the DAC midpoint, not an average of the ECG record.
#define DAC_MIDPOINT_CODE 128U
static dac_oneshot_handle_t dac;
#if defined(ECG_HAS_RECORD) && !ECG_DAC_IDLE_ONLY
extern const uint8_t ecg_start[] asm("_binary_ecg_bin_start");
extern const uint8_t ecg_end[] asm("_binary_ecg_bin_end");
static esp_timer_handle_t timer;
static volatile size_t index_sample;
static volatile unsigned playback_state; // 0 waiting, 1 playing, 2 complete, 3 aborted
static uint64_t emitted;
static int64_t epoch;
static int64_t max_late_us;

static void output_sample(void *arg)
{
    (void)arg;
    // Anchor sample zero to its actual output time after the 10-second wait.
    if (emitted == 0) {
        epoch = esp_timer_get_time();
        playback_state = 1;
    }
    const int64_t late = esp_timer_get_time()
        - (epoch + (int64_t)(emitted * 1000000ULL / 360));
    if (late > max_late_us) max_late_us = late;
    // Keep the final sample for one full sample period before returning to idle.
    if (index_sample == (size_t)(ecg_end - ecg_start)) {
        ESP_ERROR_CHECK(dac_oneshot_output_voltage(dac, DAC_MIDPOINT_CODE));
        playback_state = 2;
        ESP_LOGI(TAG, "Playback complete; max callback lateness=%lld us; holding midpoint until reset",
                 (long long)max_late_us);
        return;
    }
    ESP_ERROR_CHECK(dac_oneshot_output_voltage(dac, ecg_start[index_sample]));
    ++index_sample;
    ++emitted;
    // Rational absolute deadlines: no accumulated 2778-us rounding error.
    const int64_t next = epoch + (int64_t)(emitted * 1000000ULL / 360);
    const int64_t wait = next - esp_timer_get_time();
    // Do not silently emit a burst of compressed samples to catch up after
    // missing a deadline. This recording is invalid and must be repeated.
    if (wait <= 20) {
        ESP_ERROR_CHECK(dac_oneshot_output_voltage(dac, DAC_MIDPOINT_CODE));
        playback_state = 3;
        ESP_LOGE(TAG, "Playback aborted: missed deadline at sample %u; reset to retry",
                 (unsigned)index_sample);
        return;
    }
    ESP_ERROR_CHECK(esp_timer_start_once(timer, (uint64_t)wait));
}

static void report_progress(void *arg)
{
    (void)arg;
    for (;;) {
        // Logging outside the high-priority sample callback cannot compress
        // samples or block DAC output on a UART log mutex.
        vTaskDelay(pdMS_TO_TICKS(180000));
        ESP_LOGI(TAG, "PROGRESS record=%s samples=%u/%u state=%u",
                 ECG_PLAYBACK_RECORD, (unsigned)index_sample,
                 (unsigned)(ecg_end - ecg_start), playback_state);
        if (playback_state >= 2) break;
    }
    vTaskDelete(NULL);
}
#endif

void app_main(void)
{
    const dac_oneshot_config_t config = {.chan_id = DAC_CHAN_0}; // GPIO25, ESP32
    ESP_ERROR_CHECK(dac_oneshot_new_channel(&config, &dac));
    ESP_ERROR_CHECK(dac_oneshot_output_voltage(dac, DAC_MIDPOINT_CODE));
#if ECG_DAC_IDLE_ONLY
    ESP_LOGI(TAG, "MODE=TEST_MEAN: GPIO25 holds code %u continuously; no ECG playback",
             (unsigned)DAC_MIDPOINT_CODE);
#elif defined(ECG_HAS_RECORD)
    const size_t count = ecg_end - ecg_start;
    if (count == 0) {
        ESP_LOGE(TAG, "Empty ECG record; holding midpoint");
        return;
    }
    const esp_timer_create_args_t args = {
        .callback = output_sample,
        .dispatch_method = ESP_TIMER_TASK,
        .name = "ecg_360hz",
    };
    ESP_ERROR_CHECK(esp_timer_create(&args, &timer));
    ESP_LOGI(TAG, "RECORD=%s SAMPLES=%u BIN_SHA256=%s", ECG_PLAYBACK_RECORD,
             (unsigned)count, ECG_PLAYBACK_SHA256);
    if (xTaskCreate(report_progress, "dac_progress", 3072, NULL, 1, NULL) != pdPASS) {
        ESP_LOGE(TAG, "Cannot create playback progress task; holding midpoint");
        return;
    }
    ESP_LOGI(TAG, "MODE=PLAY_ONCE: holding midpoint for 10 s, then playing %u samples once at 360 Hz on GPIO25",
             (unsigned)count);
    ESP_ERROR_CHECK(esp_timer_start_once(timer, 10000000ULL));
#else
    ESP_LOGW(TAG, "No MIT-BIH data embedded; GPIO25 holds code 128. Prepare record then rebuild.");
#endif
}
