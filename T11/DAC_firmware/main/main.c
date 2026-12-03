#include <stddef.h>
#include <stdint.h>
#include "driver/dac_oneshot.h"
#include "esp_check.h"
#include "esp_log.h"
#include "esp_timer.h"

static const char *TAG = "playback_dac";
static dac_oneshot_handle_t dac;
#ifdef ECG_HAS_RECORD
extern const uint8_t ecg_start[] asm("_binary_ecg_bin_start");
extern const uint8_t ecg_end[] asm("_binary_ecg_bin_end");
static esp_timer_handle_t timer;
static size_t index_sample;
static uint64_t emitted;
static int64_t epoch;

static void output_sample(void *arg)
{
    (void)arg;
    ESP_ERROR_CHECK(dac_oneshot_output_voltage(dac, ecg_start[index_sample]));
    if (++index_sample == (size_t)(ecg_end - ecg_start)) index_sample = 0;
    ++emitted;
    // Rational absolute deadlines: no accumulated 2778-us rounding error.
    const int64_t next = epoch + (int64_t)(emitted * 1000000ULL / 360);
    const int64_t wait = next - esp_timer_get_time();
    ESP_ERROR_CHECK(esp_timer_start_once(timer, wait > 20 ? (uint64_t)wait : 20));
}
#endif

void app_main(void)
{
    const dac_oneshot_config_t config = {.chan_id = DAC_CHAN_0}; // GPIO25, ESP32
    ESP_ERROR_CHECK(dac_oneshot_new_channel(&config, &dac));
    ESP_ERROR_CHECK(dac_oneshot_output_voltage(dac, 128));
#ifdef ECG_HAS_RECORD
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
    ESP_LOGI(TAG, "GPIO25 DAC, 360 Hz, %u samples, looping", (unsigned)count);
    epoch = esp_timer_get_time();
    output_sample(NULL);
#else
    ESP_LOGW(TAG, "No MIT-BIH data embedded; GPIO25 holds code 128. Prepare record then rebuild.");
#endif
}
