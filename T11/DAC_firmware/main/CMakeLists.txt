# Output mode is now a menuconfig setting, saved in sdkconfig.
# Clear the previous CMake switch so a stale cache cannot mask menuconfig.
if(DEFINED ECG_DAC_IDLE_ONLY)
    message(STATUS "ECG_DAC_IDLE_ONLY retired; select T11 DAC output in menuconfig")
    unset(ECG_DAC_IDLE_ONLY CACHE)
endif()
idf_component_register(SRCS "main.c"
                       INCLUDE_DIRS "."
                       REQUIRES esp_driver_dac esp_timer)
set(ECG_RECORD_DIR "${CMAKE_CURRENT_LIST_DIR}" CACHE PATH "Prepared playback folder containing ecg.bin and ecg.json")
target_compile_definitions(${COMPONENT_LIB} PRIVATE
    ECG_DAC_IDLE_ONLY=$<BOOL:${CONFIG_ECG_DAC_MEAN_TEST}>)
if(CONFIG_ECG_DAC_MEAN_TEST)
    message(STATUS "T11 TEST_MEAN: GPIO25 holds code 128, no ECG playback")
elseif(EXISTS "${ECG_RECORD_DIR}/ecg.bin" AND EXISTS "${ECG_RECORD_DIR}/ecg.json")
    target_add_binary_data(${COMPONENT_LIB} "${ECG_RECORD_DIR}/ecg.bin" BINARY RENAME_TO ecg_bin)
    file(READ "${ECG_RECORD_DIR}/ecg.json" record_json)
    string(JSON record_id GET "${record_json}" record)
    if(NOT record_id MATCHES "^[A-Za-z0-9_-]+$")
        set(record_id "custom")
    endif()
    file(SHA256 "${ECG_RECORD_DIR}/ecg.bin" record_hash)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE
        ECG_PLAYBACK_RECORD="${record_id}" ECG_PLAYBACK_SHA256="${record_hash}")
    target_compile_definitions(${COMPONENT_LIB} PRIVATE ECG_HAS_RECORD=1)
else()
    message(FATAL_ERROR "PLAY_ONCE requires ecg.bin and ecg.json in ECG_RECORD_DIR. Run T11/eval.py prepare first.")
endif()
