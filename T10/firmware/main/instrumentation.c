/* T10: normal acquisition plus compact SD checkpoints. Reports run on PC. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <inttypes.h>
#include <unistd.h>
#include <sys/stat.h>
#include "esp_timer.h"
#include "esp_random.h"
#include "esp_log.h"
#include "driver/uart.h"
#include "driver/uart_vfs.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "components/processing/ecg_capture.h"
#include "components/metrics/pipeline_metrics.h"
#include "components/esp_ble/ecg_ble.h"
#include "drivers/timer/timer.h"
#include "drivers/sd_spi/sd_spi.h"
#include "task/Core0/StateMachine/StateMachine.h"

static volatile bool recording;
static volatile bool audit_pending;
static uint32_t boot_id, errors, sd_errors, mask;
static char journal[64], session[5], run_token[33];
static bool mixed;
static uint64_t stop_us;
static portMUX_TYPE state_lock = portMUX_INITIALIZER_UNLOCKED;
static SemaphoreHandle_t stopped;
static SemaphoreHandle_t audit_done;
/* Only short MARK/STOP commands arrive during acquisition. Final audit output
 * is synchronous after STOP, so a UART TX ring buffer is unnecessary. */
#define T10_UART_RX_BYTES 256
#define T10_CONTROL_STACK_BYTES 4096
/* Preserve fault diagnostics and state transitions without periodic logging.
 * The production state machine requests global WARN during startup, so clamp
 * that request here instead of discarding all output through a vprintf sink. */
void __real_esp_log_level_set(const char *tag, esp_log_level_t level);
void __wrap_esp_log_level_set(const char *tag, esp_log_level_t level) {
    esp_log_level_t maximum=strcmp(tag,"ECG_APP")==0 ? ESP_LOG_WARN : ESP_LOG_ERROR;
    __real_esp_log_level_set(tag,level>maximum ? maximum : level);
    if(strcmp(tag,"*")==0) __real_esp_log_level_set("ECG_APP",ESP_LOG_WARN);
}
/* Retain session error counters, without the periodic metrics reporter task. */
void __wrap_pipeline_metrics_init(void) {}

/* The header's file name identifies the production session. No per-byte hash
 * or per-sample wrapper runs during acquisition. */
static void identify(const char *path, esp_err_t result) {
    if(result!=ESP_OK) {sd_errors++;return;}
    if(!session[0] && strncmp(path,"/sdcard/E",9)==0 && strlen(path)==17) {
        memcpy(session,path+9,4);session[4]=0;
    }
    if(strcmp(path,"/sdcard/test.txt")==0) mixed=true;
}
esp_err_t __real_sd_spi_write(const char *, const void *, size_t);
esp_err_t __real_sd_spi_try_write(const char *, const void *, size_t);
esp_err_t __wrap_sd_spi_write(const char *p,const void *d,size_t n) {
    esp_err_t e=__real_sd_spi_write(p,d,n);identify(p,e);return e;
}
esp_err_t __wrap_sd_spi_try_write(const char *p,const void *d,size_t n) {
    esp_err_t e=__real_sd_spi_try_write(p,d,n);identify(p,e);return e;
}
static bool append_parts(const char *prefix,const char *line,const char *suffix) {
    FILE *f=fopen(journal,"a");
    if(!f) {errors++;return false;}
    bool ok=fputs(prefix,f)>=0 && fputs(line,f)>=0 && fputs(suffix,f)>=0;
    if(fflush(f)!=0 || fsync(fileno(f))!=0) ok=false;
    if(fclose(f)!=0) ok=false;
    if(!ok) errors++;
    return ok;
}
static bool append(const char *line) {return append_parts("",line,"");}
/* Production STOP closes recording files, but T10 still needs the filesystem
 * for the short final COUNTERS and END rows. Unmount after that audit is durable. */
void __real_sd_spi_close(void);
void __wrap_sd_spi_close(void) {
    if(audit_pending) {
        if(sd_spi_close_files()!=ESP_OK) sd_errors++;
    } else __real_sd_spi_close();
}
esp_err_t __real_ecg_pipeline_start_recording(void);
esp_err_t __wrap_ecg_pipeline_start_recording(void) {
    if(recording || audit_pending || !run_token[0]) return ESP_ERR_INVALID_STATE;
    errors=sd_errors=mask=0;session[0]=0;mixed=false;stop_us=0;
    while(xSemaphoreTake(stopped,0)==pdTRUE) {}
    while(xSemaphoreTake(audit_done,0)==pdTRUE) {}
    esp_err_t e=__real_ecg_pipeline_start_recording();
    if(e!=ESP_OK) return e;
    audit_pending=true;
    struct stat st;
    bool unique=false;
    for(unsigned i=0;i<32;i++) {
        snprintf(journal,sizeof(journal),"/sdcard/J%06lX.CSV",(unsigned long)(esp_random()&0xffffff));
        if(stat(journal,&st)!=0) {unique=true;break;}
    }
    if(!unique) {errors++;journal[0]=0;}
    char line[128];
    snprintf(line,sizeof(line),"SESSION,2,%s,%lu,%s,%u\n",run_token,(unsigned long)boot_id,session,mixed?1:0);
    if(unique) append(line);
    portENTER_CRITICAL(&state_lock);recording=true;portEXIT_CRITICAL(&state_lock);
    return e;
}
esp_err_t __real_ecg_pipeline_stop_record(void);
esp_err_t __wrap_ecg_pipeline_stop_record(void) {
    bool was_recording=recording;
    if(was_recording) stop_us=esp_timer_get_time();
    esp_err_t e=__real_ecg_pipeline_stop_record();
    if(e==ESP_OK && was_recording) {
        portENTER_CRITICAL(&state_lock);recording=false;portEXIT_CRITICAL(&state_lock);
        xSemaphoreGive(stopped);
        /* Keep the state machine out of IDLE health checks until the audit
         * closes the mounted filesystem and releases its runtime allocations. */
        if(xSemaphoreTake(audit_done,pdMS_TO_TICKS(600000))!=pdTRUE) {
            errors++;
            return ESP_ERR_TIMEOUT;
        }
    } else if(e!=ESP_OK) errors++;
    return e;
}
static void mark(unsigned id,uint64_t reference) {
    if(!recording || id>3 || (mask&(1U<<id))) {errors++;return;}
    uint64_t when=esp_timer_get_time();ecg_capture_stats_t s=ecg_capture_stats();
    char line[160];
    snprintf(line,sizeof(line),"MARK,%u,%"PRIu64",%"PRIu64",%"PRIu64"\n",id,reference,when,s.acquired);
    if(append(line)) mask|=1U<<id;
}
/* Only compact CSV evidence is written on the device. File discovery, hashes,
 * JSON and report generation belong to the laptop after physical SD readback. */
static void finish(void) {
    ecg_capture_stats_t s=ecg_capture_stats();
    pipeline_deadlines_t d=pipeline_metrics_deadlines();
    ecg_ble_stats_t ble=ecg_ble_stats();
    char line[192];
    snprintf(line,sizeof(line),"COUNTERS,%"PRIu64",%"PRIu64",%"PRIu64",%lu,%"PRIu64",%"PRIu64",%"PRIu64",%lu,%lu\n",
        s.raw_drops,s.adc_errors,s.window_misses,(unsigned long)Timer_SkippedReleases(),
        d.sd_drops,d.ble_drops,d.notify_overruns,(unsigned long)ble.failures,(unsigned long)ble.not_ready);
    append(line);
    snprintf(line,sizeof(line),"END,%"PRIu64",%"PRIu64",%"PRIu64",%lu,%lu,%lu\n",
        stop_us,s.acquired,s.processed,(unsigned long)mask,(unsigned long)errors,(unsigned long)sd_errors);
    append(line);
    __real_sd_spi_close();
    audit_pending=false;
    /* A short acknowledgement only; no waveform data or JSON on UART. */
    printf("T10_STOPPED,%s,%lu,%lu,%lu\n",run_token,(unsigned long)boot_id,
        (unsigned long)errors,(unsigned long)sd_errors);
    fflush(stdout);
    xSemaphoreGive(audit_done);
}
static void control(void *unused) {
    (void)unused;char command[96];size_t length=0;uint8_t byte;bool overflow=false;
    for(;;) {
        if(xSemaphoreTake(stopped,0)==pdTRUE) {
            if(stop_us && audit_pending) finish();
            continue;
        }
        if(uart_read_bytes(UART_NUM_0,&byte,1,pdMS_TO_TICKS(100))!=1) continue;
        if(byte=='\r') continue;
        if(byte!='\n') {if(length+1<sizeof(command)) command[length++]=byte;else overflow=true;continue;}
        command[length]=0;length=0;
        if(overflow) {overflow=false;errors++;continue;}
        unsigned id;unsigned long long reference;
        if(strncmp(command,"ARM ",4)==0) {
            const char *token=command+4;
            bool valid=strlen(token)==32;
            for(unsigned i=0;valid && i<32;i++)
                valid=(token[i]>='0'&&token[i]<='9') || (token[i]>='a'&&token[i]<='f');
            if(valid && !recording && !audit_pending) {
                memcpy(run_token,token,33);
                printf("T10_READY,%s\n",run_token);fflush(stdout);
            } else {puts("T10_ARM_FAILED");fflush(stdout);}
        } else if(sscanf(command,"MARK %u %llu",&id,&reference)==2) {
            /* Baseline may arrive while the normal BLE START is completing. */
            if(id==0) for(unsigned k=0;k<250&&!recording;k++) vTaskDelay(pdMS_TO_TICKS(100));
            mark(id,reference);
        } else if(!strcmp(command,"STOP")) {
            if(recording) {
                if(state_machine_notify(SM_BLE_STOP_CMD_EVENT,ESP_OK)!=ESP_OK) {
                    puts("T10_STOP_FAILED");fflush(stdout);continue;
                }
            } else if(!audit_pending) {puts("T10_STOP_FAILED");fflush(stdout);}
        }
    }
}
static void uart_init(void *done) {
    ESP_ERROR_CHECK(uart_driver_install(UART_NUM_0,T10_UART_RX_BYTES,0,0,NULL,0));
    uart_vfs_dev_use_driver(UART_NUM_0);
    uart_vfs_dev_port_set_tx_line_endings(UART_NUM_0,ESP_LINE_ENDINGS_LF);
    xSemaphoreGive((SemaphoreHandle_t)done);vTaskDelete(NULL);
}
void __real_app_main(void);
void __wrap_app_main(void) {
    boot_id=esp_random();stopped=xSemaphoreCreateBinary();if(!stopped) abort();
    audit_done=xSemaphoreCreateBinary();if(!audit_done) abort();
    esp_log_level_set("*",ESP_LOG_ERROR);
    SemaphoreHandle_t done=xSemaphoreCreateBinary();if(!done) abort();
    if(xTaskCreatePinnedToCore(uart_init,"T10_UART_INIT",3072,done,6,NULL,1)!=pdPASS) abort();
    xSemaphoreTake(done,portMAX_DELAY);vSemaphoreDelete(done);
    __real_app_main();
    if(xTaskCreatePinnedToCore(control,"T10_CONTROL",T10_CONTROL_STACK_BYTES,NULL,2,NULL,0)!=pdPASS) abort();
}
