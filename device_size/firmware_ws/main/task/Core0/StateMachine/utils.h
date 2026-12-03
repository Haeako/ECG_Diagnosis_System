#ifndef ECG_SM_UTILS_H
#define ECG_SM_UTILS_H

#include "StateMachine.h"
#include "driver/gpio.h"
#include "freertos/FreeRTOS.h"
#include "utils/user_button.h"

#define RECORD_BUTTON_GPIO_NUM       GPIO_NUM_16
#define RED_LED_GPIO                 GPIO_NUM_25
#define GREEN_LED_GPIO               GPIO_NUM_27
#define BLUE_LED_GPIO                GPIO_NUM_26
#define SD_DET_GPIO_NUM              GPIO_NUM_35
#define SD_DET_GPIO_BIT_MASK         (1ULL << SD_DET_GPIO_NUM)
#define SD_DET_GPIO_ALLOC_FLAG       0
#define TASK_PERIOD_MS              20U
#define TASK_ASSIGNED_CORE          0
#define STATE_EVENT_QUEUE_LEN       16U
#define TASK_TICK_TO_WAIT           pdMS_TO_TICKS(TASK_PERIOD_MS)
#define PREPARE_LED_STEP_MS         150U

/* Active-low LEDs; PREPARE cycles red, green, blue. */
static inline TickType_t update_leds(TickType_t now, MODE mode)
{
    static const gpio_num_t colors[] = {RED_LED_GPIO, GREEN_LED_GPIO, BLUE_LED_GPIO};
    static gpio_num_t lit = GPIO_NUM_NC;
    static MODE previous = FAULT_MODE;
    static TickType_t prepare_start;
    gpio_num_t next = RED_LED_GPIO;
    TickType_t wait = TASK_TICK_TO_WAIT;

    if (mode == SETUP_MODE) {
        if (previous != SETUP_MODE) prepare_start = now;
        const TickType_t step = pdMS_TO_TICKS(PREPARE_LED_STEP_MS) > 0
            ? pdMS_TO_TICKS(PREPARE_LED_STEP_MS) : 1;
        const TickType_t elapsed = now - prepare_start;
        const TickType_t remaining = step - elapsed % step;
        next = colors[(elapsed / step) % 3U];
        if (remaining < wait) wait = remaining;
    } else if (mode == IDLE_MODE) {
        next = GREEN_LED_GPIO;
    } else if (mode == RECORD_MODE) {
        next = BLUE_LED_GPIO;
    }
    previous = mode;

    if (next != lit) {
        /* Turn the other cathodes off before lighting the new one. */
        for (unsigned i = 0; i < 3U; ++i) {
            if (colors[i] != next) ESP_ERROR_CHECK(gpio_set_level(colors[i], 1));
        }
        ESP_ERROR_CHECK(gpio_set_level(next, 0));
        lit = next;
    }
    return wait;
}

/* Configure inputs and return the initial SD card-detect level. */
static inline int state_inputs_init(gpio_isr_t sd_handler)
{
    ESP_ERROR_CHECK(user_button_init(RECORD_BUTTON_GPIO_NUM, GPIO_NUM_NC));
    const gpio_config_t config = {
        .pin_bit_mask = SD_DET_GPIO_BIT_MASK,
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_DISABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_ANYEDGE,
    };
    ESP_ERROR_CHECK(gpio_config(&config));
    const int level = gpio_get_level(SD_DET_GPIO_NUM);
    const esp_err_t ret = gpio_install_isr_service(SD_DET_GPIO_ALLOC_FLAG);
    if (ret != ESP_ERR_INVALID_STATE) ESP_ERROR_CHECK(ret);
    ESP_ERROR_CHECK(gpio_isr_handler_add(SD_DET_GPIO_NUM, sd_handler, NULL));
    return level;
}

#endif
