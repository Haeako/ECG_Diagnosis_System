idf_component_register(SRCS "main.c"
                       INCLUDE_DIRS "."
                       REQUIRES esp_driver_dac esp_timer)
if(EXISTS "${CMAKE_CURRENT_LIST_DIR}/ecg.bin")
    target_add_binary_data(${COMPONENT_LIB} "${CMAKE_CURRENT_LIST_DIR}/ecg.bin" BINARY)
    target_compile_definitions(${COMPONENT_LIB} PRIVATE ECG_HAS_RECORD=1)
else()
    message(WARNING "No main/ecg.bin: DAC will hold midpoint. Run scripts/prepare_record.py first.")
endif()
