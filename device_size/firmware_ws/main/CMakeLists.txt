option(PIPELINE_METRICS_ENABLED "Enable pipeline performance metrics" OFF)
set(metrics_sources)
if(PIPELINE_METRICS_ENABLED)
    list(APPEND metrics_sources "components/metrics/pipeline_metrics.c")
endif()

idf_component_register(
    SRCS
        "main.c"
        "utils/app_recovery.c"
        "utils/user_button.c"
        "task/Core0/StateMachine/StateMachine.c"
        "task/Core1/ECGPipeline/ecg_pipeline.c"
        "task/Core1/ECGPipeline/ExFeature/ExtractFeature.c"
        "components/qrs_detector/fast_qrs_port.c"
        "components/processing/ecg_processor.c"
        "components/processing/ecg_capture.c"
        "task/Core0/BLETransmit/ble_transmit.c"
        "components/filter/SBfilter.c"
        "components/af_model/af_model_int8.c"
        "components/af_model/af_runtime.c"
        "components/battery/battery.c"
        "drivers/adc/adc.c"
        "drivers/timer/timer.c"
        "drivers/sd_spi/sd_spi.c"
        "components/esp_ble/ecg_ble.c"
        "components/ring_buffer/ring_buffer.c"
        ${metrics_sources}
        "components/sqi_gate/sqi_runtime.c"
        "components/sqi_gate/sqi_orphanidou.c"
        "components/sqi_gate/sqi_template_matching.c"
    INCLUDE_DIRS "." "task/Core1/ECGPipeline"
                 "task/Core1/ECGPipeline/ExFeature"
                 "task/Core0/StateMachine" "task/Core0/BLETransmit"
    PRIV_REQUIRES bt nvs_flash esp_timer
                  esp_adc esp_driver_gpio esp_driver_gptimer
                  esp_driver_spi esp_driver_sdspi esp_ringbuf
                  fatfs sdmmc vfs
)
target_compile_definitions(${COMPONENT_LIB} PRIVATE
    PIPELINE_METRICS_ENABLED=$<BOOL:${PIPELINE_METRICS_ENABLED}>)

# One common diagnostic macro for application sources.
option(DEBUG "Enable application debug diagnostics" ON)
if(DEBUG)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE DEBUG)
endif()
