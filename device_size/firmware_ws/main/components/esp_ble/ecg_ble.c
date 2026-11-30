#include "ecg_ble.h"

#include <stdbool.h>
#include <string.h>

#include "esp_log.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "host/ble_hs.h"
#include "host/ble_att.h"
#include "host/ble_uuid.h"
#include "host/util/util.h"
#include "nimble/nimble_port.h"
#include "os/os_mbuf.h"
#include "services/gap/ble_svc_gap.h"
#include "services/gatt/ble_svc_gatt.h"
#include "components/sqi_gate/sqi_runtime.h"
#include "components/battery/battery.h"
#include "esp_timer.h"

/* 7b9a0001-6e6f-4e69-8d65-636700000001 */
static const ble_uuid128_t ecg_service_uuid = BLE_UUID128_INIT(
    0x01, 0x00, 0x00, 0x00, 0x67, 0x63, 0x65, 0x8d,
    0x69, 0x4e, 0x6f, 0x6e, 0x01, 0x00, 0x9a, 0x7b);
/* 7b9a0002-6e6f-4e69-8d65-636700000001 */
static const ble_uuid128_t ecg_data_uuid = BLE_UUID128_INIT(
    0x01, 0x00, 0x00, 0x00, 0x67, 0x63, 0x65, 0x8d,
    0x69, 0x4e, 0x6f, 0x6e, 0x02, 0x00, 0x9a, 0x7b);
/* 7b9a0003-6e6f-4e69-8d65-636700000001 */
static const ble_uuid128_t ecg_command_uuid = BLE_UUID128_INIT(
    0x01, 0x00, 0x00, 0x00, 0x67, 0x63, 0x65, 0x8d,
    0x69, 0x4e, 0x6f, 0x6e, 0x03, 0x00, 0x9a, 0x7b);

static const char *TAG = "ECG_BLE";
static uint8_t own_addr_type;
static volatile uint16_t conn_handle = BLE_HS_CONN_HANDLE_NONE;
static uint16_t data_handle;
static uint16_t command_handle;
static volatile bool notify_enabled, indicate_enabled, tx_stalled;
static volatile int ack_status;
static SemaphoreHandle_t indication_done;
static ecg_ble_command_cb_t command_callback;

/* Both packet types fit the default 20-byte ATT payload. */
typedef struct __attribute__((packed)) {
    uint8_t version;
    uint8_t type;
    uint8_t count;
    uint8_t reserved;
    uint32_t first_sample_index;
    uint64_t first_timestamp_us;
    int16_t samples[96];
} ecg_ble_batch_packet_t;

typedef struct __attribute__((packed)) {
    uint8_t version;
    uint8_t type;
    uint8_t flags;
    uint8_t sqi_rule_mask;
    uint64_t timestamp_us;
    uint16_t bpm;
    uint16_t rr_interval_ms;
    uint8_t sqi_score;
    uint8_t sqi_status;
    uint16_t af_probability_x10000;
    uint16_t af_score;
    uint16_t af_event_id;
} ecg_ble_event_packet_t;

#define ECG_BLE_PROTOCOL_VERSION 1U
#define ECG_BLE_PACKET_BATCH     1U
#define ECG_BLE_PACKET_EVENT     2U
#define ECG_BLE_BATCH_SAMPLES    96U
#define ECG_BLE_EVENT_R_PEAK     (1U << 0)
#define ECG_BLE_EVENT_AF_RAW     (1U << 1)
#define ECG_BLE_EVENT_AF_CONFIRM (1U << 2)
#define ECG_BLE_EVENT_AF_NEW     (1U << 3)
#define ECG_BLE_EVENT_BAD_SQI    (1U << 4)

_Static_assert(sizeof(ecg_ble_batch_packet_t) == 208U, "BLE batch layout");
_Static_assert(sizeof(ecg_ble_event_packet_t) == 24U, "BLE microsecond event layout");

static int ecg_ble_gap_event(struct ble_gap_event *event, void *arg);
static int ecg_ble_data_access(uint16_t conn_handle,
                               uint16_t attr_handle,
                               struct ble_gatt_access_ctxt *ctxt,
                               void *arg);
static int ecg_ble_command_access(uint16_t conn_handle,
                                  uint16_t attr_handle,
                                  struct ble_gatt_access_ctxt *ctxt,
                                  void *arg);
static uint8_t latest_packet[208];
static uint8_t latest_packet_len;
static ecg_ble_batch_packet_t pending_batch;
static ecg_ble_event_packet_t pending_events[8];
static unsigned pending_event_count;
static ecg_ble_stats_t tx_stats;
static uint32_t last_sqi_event_window = UINT32_MAX;
static uint32_t last_af_event_window = UINT32_MAX;

static unsigned ecg_ble_batch_capacity(void)
{
    unsigned mtu=ble_att_mtu(conn_handle);
    unsigned capacity=mtu>=23U ? (mtu-3U-16U)/2U : 2U;
    unsigned maximum=indicate_enabled ? ECG_BLE_BATCH_SAMPLES : 32U;
    return capacity<maximum ? capacity : maximum;
}

void ble_store_config_init(void);

static const struct ble_gatt_svc_def ecg_gatt_services[] = {
    {
        .type = BLE_GATT_SVC_TYPE_PRIMARY,
        .uuid = &ecg_service_uuid.u,
        .characteristics = (struct ble_gatt_chr_def[]) {
            {
                .uuid = &ecg_data_uuid.u,
                .access_cb = ecg_ble_data_access,
                .val_handle = &data_handle,
                .flags = BLE_GATT_CHR_F_READ | BLE_GATT_CHR_F_NOTIFY | BLE_GATT_CHR_F_INDICATE,
            },
            {
                .uuid = &ecg_command_uuid.u,
                .access_cb = ecg_ble_command_access,
                .val_handle = &command_handle,
                .flags = BLE_GATT_CHR_F_WRITE | BLE_GATT_CHR_F_WRITE_NO_RSP,
            },
            { 0 },
        },
    },
    { 0 },
};

static int ecg_ble_data_access(uint16_t connection_handle,
                               uint16_t attr_handle,
                               struct ble_gatt_access_ctxt *ctxt,
                               void *arg)
{
    (void)connection_handle;
    (void)attr_handle;
    (void)arg;

    if (ctxt->op != BLE_GATT_ACCESS_OP_READ_CHR) {
        return BLE_ATT_ERR_UNLIKELY;
    }

    return os_mbuf_append(ctxt->om, latest_packet, latest_packet_len) == 0
               ? 0
               : BLE_ATT_ERR_INSUFFICIENT_RES;
}

static bool ecg_ble_parse_command(const char *text, ecg_ble_command_t *command)
{
    if (strcmp(text, "start") == 0) {
        *command = ECG_BLE_COMMAND_START;
        return true;
    }
    if (strcmp(text, "stop") == 0) {
        *command = ECG_BLE_COMMAND_STOP;
        return true;
    }
    return false;
}

static int ecg_ble_command_access(uint16_t connection_handle,
                                  uint16_t attr_handle,
                                  struct ble_gatt_access_ctxt *ctxt,
                                  void *arg)
{
    (void)connection_handle;
    (void)attr_handle;
    (void)arg;

    if (ctxt->op != BLE_GATT_ACCESS_OP_WRITE_CHR) {
        return BLE_ATT_ERR_UNLIKELY;
    }

    uint16_t len = OS_MBUF_PKTLEN(ctxt->om);
    char command_text[16];
    if (len == 0 || len >= sizeof(command_text)) {
        return BLE_ATT_ERR_INVALID_ATTR_VALUE_LEN;
    }
    if (os_mbuf_copydata(ctxt->om, 0, len, command_text) != 0) {
        return BLE_ATT_ERR_UNLIKELY;
    }
    command_text[len] = '\0';

    ecg_ble_command_t command;
    if (!ecg_ble_parse_command(command_text, &command)) {
        ESP_LOGW(TAG, "Unknown command: %s", command_text);
        return BLE_ATT_ERR_UNLIKELY;
    }

    if (command_callback != NULL) {
        command_callback(command);
    }
    return 0;
}

void ecg_ble_set_command_callback(ecg_ble_command_cb_t callback)
{
    command_callback = callback;
}

static void ecg_ble_advertise(void)
{
    struct ble_hs_adv_fields fields = { 0 };
    struct ble_gap_adv_params params = { 0 };
    const char *name = ble_svc_gap_device_name();
    int rc;

    fields.flags = BLE_HS_ADV_F_DISC_GEN | BLE_HS_ADV_F_BREDR_UNSUP;
    fields.uuids128 = (ble_uuid128_t *)&ecg_service_uuid;
    fields.num_uuids128 = 1;
    fields.uuids128_is_complete = 1;

    rc = ble_gap_adv_set_fields(&fields);
    if (rc != 0) {
        ESP_LOGE(TAG, "Cannot set advertising data: %d", rc);
        return;
    }

    struct ble_hs_adv_fields response_fields = { 0 };
    response_fields.name = (const uint8_t *)name;
    response_fields.name_len = strlen(name);
    response_fields.name_is_complete = 1;
    rc = ble_gap_adv_rsp_set_fields(&response_fields);
    if (rc != 0) {
        ESP_LOGE(TAG, "Cannot set scan response data: %d", rc);
        return;
    }

    params.conn_mode = BLE_GAP_CONN_MODE_UND;
    params.disc_mode = BLE_GAP_DISC_MODE_GEN;
    params.itvl_min = BLE_GAP_ADV_ITVL_MS(CONFIG_ECG_BLE_ADV_INTERVAL_MS);
    params.itvl_max = BLE_GAP_ADV_ITVL_MS(CONFIG_ECG_BLE_ADV_INTERVAL_MS + 10);
    rc = ble_gap_adv_start(own_addr_type, NULL, BLE_HS_FOREVER,
                           &params, ecg_ble_gap_event, NULL);
    if (rc != 0) {
        ESP_LOGE(TAG, "Cannot start advertising: %d", rc);
    }
}

static int ecg_ble_gap_event(struct ble_gap_event *event, void *arg)
{
    switch (event->type) {
    case BLE_GAP_EVENT_CONNECT:
        if (event->connect.status == 0) {
            conn_handle = event->connect.conn_handle;
            tx_stalled=false;
            struct ble_gap_upd_params params = {.itvl_min=12,.itvl_max=24,.latency=0,.supervision_timeout=400};
            (void)ble_gap_update_params(conn_handle,&params);
            ESP_LOGW(TAG, "Central connected handle=%u",
                     (unsigned)conn_handle);
        } else {
            ESP_LOGW(TAG, "Connect attempt failed status=%d",
                     event->connect.status);
            ecg_ble_advertise();
        }
        break;
    case BLE_GAP_EVENT_DISCONNECT:
        ESP_LOGW(TAG, "Central disconnected reason=%d",
                 event->disconnect.reason);
        conn_handle = BLE_HS_CONN_HANDLE_NONE;
        notify_enabled = indicate_enabled = false;
        ack_status=BLE_HS_ENOTCONN;
        if(indication_done) xSemaphoreGive(indication_done);
        ecg_ble_advertise();
        break;
    case BLE_GAP_EVENT_ADV_COMPLETE:
        ecg_ble_advertise();
        break;
    case BLE_GAP_EVENT_SUBSCRIBE:
        if (event->subscribe.attr_handle == data_handle) {
            indicate_enabled = event->subscribe.cur_indicate != 0;
            notify_enabled = event->subscribe.cur_notify != 0 || indicate_enabled;
            ESP_LOGW(TAG,"Notifications enabled=%d mtu=%u batch_capacity=%u",notify_enabled,(unsigned)ble_att_mtu(conn_handle),ecg_ble_batch_capacity());
        }
        break;
    case BLE_GAP_EVENT_NOTIFY_TX:
        if(event->notify_tx.indication && event->notify_tx.attr_handle==data_handle
            && event->notify_tx.conn_handle==conn_handle && event->notify_tx.status!=0) {
            ack_status=event->notify_tx.status;
            if(indication_done) xSemaphoreGive(indication_done);
        }
        break;
    default:
        break;
    }
    return 0;
}

static void ecg_ble_on_sync(void)
{
    int rc = ble_hs_util_ensure_addr(0);
    if (rc != 0) {
        ESP_LOGE(TAG, "No usable BLE identity address: %d", rc);
        return;
    }

    rc = ble_hs_id_infer_auto(0, &own_addr_type);
    if (rc != 0) {
        ESP_LOGE(TAG, "Cannot determine BLE address: %d", rc);
        return;
    }
    ecg_ble_advertise();
}

static void ecg_ble_on_reset(int reason)
{
    ESP_LOGE(TAG, "NimBLE host reset, reason=%d", reason);
}

static void ecg_ble_host_task(void *param)
{
    (void)param;
    nimble_port_run();
    vTaskDelete(NULL);
}

esp_err_t ecg_ble_init(void)
{
    indication_done=xSemaphoreCreateBinary();
    if(!indication_done) return ESP_ERR_NO_MEM;
    int rc = nimble_port_init();
    if (rc != ESP_OK) {
        return rc;
    }

    ble_hs_cfg.reset_cb = ecg_ble_on_reset;
    ble_hs_cfg.sync_cb = ecg_ble_on_sync;
    ble_hs_cfg.store_status_cb = ble_store_util_status_rr;
    ble_store_config_init();

    ble_svc_gap_init();
    ble_svc_gatt_init();

    rc = ble_svc_gap_device_name_set(CONFIG_ECG_BLE_DEVICE_NAME);
    if (rc == 0) {
        rc = ble_gatts_count_cfg(ecg_gatt_services);
    }
    if (rc == 0) {
        rc = ble_gatts_add_svcs(ecg_gatt_services);
    }
    if (rc != 0) {
        ESP_LOGE(TAG, "GATT initialization failed: %d", rc);
        return ESP_FAIL;
    }

    if (xTaskCreatePinnedToCore(ecg_ble_host_task, "NimBLE Host", 4096, NULL, 5,
                                NULL, 0)
        != pdPASS) {
        ESP_LOGE(TAG, "Cannot create NimBLE host task");
        return ESP_ERR_NO_MEM;
    }

    return ESP_OK;
}

bool ecg_ble_ready(void) { return notify_enabled && !tx_stalled && conn_handle != BLE_HS_CONN_HANDLE_NONE; }
ecg_ble_stats_t ecg_ble_stats(void) { return tx_stats; }
static bool ecg_ble_send_packet(const void *packet, uint8_t length)
{
    memcpy(latest_packet, packet, length);
    latest_packet_len = length;
    for (unsigned attempt=0; attempt<20; ++attempt) {
        if (!ecg_ble_ready()) { tx_stats.not_ready++; return false; }
        bool confirmed=indicate_enabled;
        if(confirmed) { (void)xSemaphoreTake(indication_done,0); ack_status=0; }
        int64_t sent_us=esp_timer_get_time();
        struct os_mbuf *om = ble_hs_mbuf_from_flat(packet,length);
        int rc=BLE_HS_ENOMEM;
        if(om) rc=confirmed ? ble_gatts_indicate_custom(conn_handle,data_handle,om)
                           : ble_gatts_notify_custom(conn_handle,data_handle,om);
        /* Both NimBLE APIs consume om on success and error. */
        if (!rc) {
            if(confirmed) {
                if(xSemaphoreTake(indication_done,pdMS_TO_TICKS(500))!=pdTRUE) {
                    tx_stats.ack_timeouts++;tx_stats.failures++;tx_stalled=true;
                    return false; /* Never reuse an outstanding indication. */
                }
                if(ack_status!=BLE_HS_EDONE) { tx_stats.failures++;return false; }
                uint32_t us=(uint32_t)(esp_timer_get_time()-sent_us);
                if(us>tx_stats.ack_max_us)tx_stats.ack_max_us=us;
                tx_stats.indication_acks++;
            }
            tx_stats.packets++; return true;
        }
        tx_stats.retries++;
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    tx_stats.failures++;
    return false;
}
static bool send_event(const ecg_ble_event_packet_t *event)
{
 if(ble_att_mtu(conn_handle)>=27U)return ecg_ble_send_packet(event,sizeof(*event));
 uint8_t legacy[20];memcpy(legacy,event,4);legacy[0]=1;
 uint32_t ms=(uint32_t)((event->timestamp_us+500U)/1000U);
 memcpy(legacy+4,&ms,4);memcpy(legacy+8,&event->bpm,12);
 return ecg_ble_send_packet(legacy,sizeof(legacy));
}
static void flush_events(void)
{
    if(!pending_event_count)return;
    if(ble_att_mtu(conn_handle)>=27U)(void)ecg_ble_send_packet(pending_events,sizeof(*pending_events)*pending_event_count);
    else for(unsigned i=0;i<pending_event_count;i++)(void)send_event(&pending_events[i]);
    pending_event_count=0;
}
static void flush_wave(void)
{
    if (!pending_batch.count) return;
    if (ecg_ble_send_packet(&pending_batch,16U+2U*pending_batch.count)) tx_stats.samples += pending_batch.count;
    memset(&pending_batch,0,sizeof(pending_batch));
}

void ecg_ble_flush(void)
{
    flush_wave();flush_events();
}

void ecg_ble_begin_session(void)
{
    ecg_ble_flush();
    memset(&tx_stats,0,sizeof(tx_stats));
    last_sqi_event_window = last_af_event_window = UINT32_MAX;
}

void ecg_ble_notify_battery(void)
{
    static uint32_t lastSentMs;
    uint32_t nowMs = (uint32_t)(esp_timer_get_time() / 1000);
    if (!notify_enabled || conn_handle == BLE_HS_CONN_HANDLE_NONE
        || (uint32_t)(nowMs - lastSentMs) < 5000U) {
        return;
    }
    lastSentMs = nowMs;
    BatteryReading reading = battery_snapshot(nowMs);
    /* <BBBBIHBB8s>: version,type,flags,reserved,time,mV,percent,charging,reserved.
     * Charging is unknown: TP4056 CHRG/STDBY are not connected to the ESP32. */
    uint8_t packet[20] = { 1, 3, 0, 0 };
    uint32_t timestampMs = reading.timestamp_ms;
    for (unsigned i = 0; i < 4; ++i) {
        packet[4U + i] = (uint8_t)(timestampMs >> (8U * i));
    }
    packet[10] = 255U;
    packet[11] = 255U;
    if (reading.valid) {
        packet[2] = 1U | (reading.low ? 2U : 0U);
        packet[8] = (uint8_t)reading.millivolts;
        packet[9] = (uint8_t)(reading.millivolts >> 8);
        packet[10] = reading.percent;
    }
    ecg_ble_send_packet(packet, sizeof(packet));
}

void ecg_ble_notify(const ecg_record_t *sample)
{
    if (sample == NULL) return;
    if (!ecg_ble_ready()) { if (!sample->analysis_event) tx_stats.not_ready++; return; }
    if (!sample->analysis_event) {
        if (pending_batch.count && sample->sample_index != pending_batch.first_sample_index + pending_batch.count)
            flush_wave();
        if (!pending_batch.count) {
            pending_batch.version=4; pending_batch.reserved=1; pending_batch.type=ECG_BLE_PACKET_BATCH;
            pending_batch.first_sample_index=sample->sample_index;
            pending_batch.first_timestamp_us=sample->scheduled_us;
        }
        pending_batch.samples[pending_batch.count++]=sample->corrected;
        if (pending_batch.count>=ecg_ble_batch_capacity()) {flush_wave();flush_events();}
    }

    bool sqi_changed = sample->sqi_status != ECG_SQI_INSUFFICIENT
        && sample->sqi_window_id != last_sqi_event_window;
    bool af_changed = sample->af_valid
        && sample->af_window_id != last_af_event_window;
    if (!sample->is_peak && !sqi_changed && !af_changed
        && !sample->af_new_event) return;

    ecg_ble_event_packet_t event = {
        .version = 5,
        .type = ECG_BLE_PACKET_EVENT,
        .sqi_rule_mask = sample->sqi_rule_mask,
        .timestamp_us = sample->is_peak && sample->r_peak_time_us != 0U
            ? sample->r_peak_time_us : sample->sample_time_us,
        .bpm = sample->bpm,
        .rr_interval_ms = sample->rr_interval_ms,
        .sqi_score = sample->sqi_score,
        .sqi_status = sample->sqi_status,
        .af_probability_x10000 = sample->af_probability_x10000,
        .af_score = sample->af_score,
        .af_event_id = sample->af_event_id,
    };
    if (sample->is_peak) event.flags |= ECG_BLE_EVENT_R_PEAK;
    if (sample->af_raw_prediction) event.flags |= ECG_BLE_EVENT_AF_RAW;
    if (sample->af_confirmed) event.flags |= ECG_BLE_EVENT_AF_CONFIRM;
    if (sample->af_new_event) event.flags |= ECG_BLE_EVENT_AF_NEW;
    if (sample->sqi_status == ECG_SQI_UNUSABLE) {
        event.flags |= ECG_BLE_EVENT_BAD_SQI;
    }
    if(indicate_enabled) {
        pending_events[pending_event_count++]=event;
        unsigned mtu=ble_att_mtu(conn_handle);
        unsigned limit=mtu>=23U ? (mtu-3U)/sizeof(event) : 1U;
        if(!limit)limit=1U;
        if(limit>8U)limit=8U;
        if(pending_event_count>=limit)flush_events();
    } else if (!send_event(&event)) return;
    if (sqi_changed) last_sqi_event_window = sample->sqi_window_id;
    if (af_changed) last_af_event_window = sample->af_window_id;
}

/* Diagnostic notification bypasses ECG packet formatting and retries. */
int ecg_ble_probe_send(uint32_t sequence)
{
    if(!ecg_ble_ready())return BLE_HS_ENOTCONN;
    uint8_t payload[20];memset(payload,0xA5,sizeof(payload));
    for(unsigned i=0;i<4;i++)payload[i]=(uint8_t)(sequence>>(8*i));
    struct os_mbuf *om=ble_hs_mbuf_from_flat(payload,sizeof(payload));
    if(!om)return BLE_HS_ENOMEM;
    return ble_gatts_notify_custom(conn_handle,data_handle,om);
}
