option(ECG_DSP_BLE_PROBE "Isolate live ADC/DSP with fixed BLE notifications, no SD" OFF)
if(ECG_DSP_BLE_PROBE)
    set(ECG_PROBE_ASPECT "ALL" CACHE STRING "Probe modules: BPM, BPM_AF, BPM_AF_ORPH or ALL")
    set_property(CACHE ECG_PROBE_ASPECT PROPERTY STRINGS BPM BPM_AF BPM_AF_ORPH ALL)
    if(ECG_PROBE_ASPECT STREQUAL "BPM")
        set(probe_processing "components/processing/ecg_processor_qrs_only.c")
    elseif(ECG_PROBE_ASPECT STREQUAL "BPM_AF")
        set(probe_processing "components/processing/ecg_processor_qrs_af.c"
            "components/af_model/af_runtime.c" "components/af_model/af_model_int8.c")
    elseif(ECG_PROBE_ASPECT STREQUAL "BPM_AF_ORPH")
        set(probe_processing "components/processing/ecg_processor.c"
            "components/af_model/af_runtime.c" "components/af_model/af_model_int8.c"
            "components/sqi_gate/sqi_runtime_orphanidou_only.c"
            "components/sqi_gate/sqi_orphanidou.c")
    elseif(ECG_PROBE_ASPECT STREQUAL "ALL")
        set(probe_processing "components/processing/ecg_processor.c"
            "components/af_model/af_runtime.c" "components/af_model/af_model_int8.c"
            "components/sqi_gate/sqi_runtime.c" "components/sqi_gate/sqi_orphanidou.c"
            "components/sqi_gate/sqi_template_matching.c")
    else()
        message(FATAL_ERROR "ECG_PROBE_ASPECT must be BPM, BPM_AF, BPM_AF_ORPH or ALL")
    endif()
    configure_file(probe_modules.h.in ${CMAKE_CURRENT_BINARY_DIR}/probe_modules.h @ONLY)
    idf_component_register(SRCS "dsp_ble_probe.c"
        "components/esp_ble/ecg_ble.c" "components/battery/battery.c"
        "drivers/adc/adc.c" "drivers/timer/timer.c"
        "components/processing/ecg_capture.c" ${probe_processing}
        "task/Core1/ECGPipeline/ExFeature/ExtractFeature.c"
        "components/filter/SBfilter.c" "components/qrs_detector/fast_qrs_port.c"
        INCLUDE_DIRS "." "task/Core1/ECGPipeline/ExFeature" "${CMAKE_CURRENT_BINARY_DIR}"
        PRIV_REQUIRES bt nvs_flash esp_timer esp_adc esp_driver_gptimer)
    option(DEBUG "Enable diagnostics" ON)
    if(DEBUG)
        target_compile_definitions(${COMPONENT_LIB} PRIVATE DEBUG)
    endif()
    return()
endif()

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
