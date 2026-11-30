#include "esp_log.h"
#include "task/Core0/StateMachine/StateMachine.h"

void app_main(void)
{
#ifdef DEBUG
    ESP_LOGW("ECG_MAIN", "DEPLOY: live ADC -> FastQRS + waveform SQI (Orphanidou/template) + AF; SD + real BLE; probe disabled");
#endif
    if (state_machine_start() != ESP_OK) {
        ESP_LOGE("ECG_MAIN", "Application startup failed");
    }
}
