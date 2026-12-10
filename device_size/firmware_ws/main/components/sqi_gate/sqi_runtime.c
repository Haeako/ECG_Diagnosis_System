#include "sqi_runtime.h"
#include "sqi_fusion.h"
#include "sqi_orphanidou.h"
#include <math.h>
#include <string.h>
#ifdef ESP_PLATFORM
#include "esp_timer.h"
#include "esp_log.h"
#endif
static ecg_sqi_result_t latest;
static ecg_sqi_result_t unavailable(uint32_t id)
{
    return (ecg_sqi_result_t){.score=ECG_SQI_INSUFFICIENT_SCORE,
        .status=ECG_SQI_INSUFFICIENT,.template_correlation_x1000=-1000,
        .window_id=id,.bsqi=NAN,.template_match=NAN,.fusion=NAN};
}
void sqi_runtime_reset(uint32_t now_ms)
{
    (void)now_ms; latest=unavailable(0);
    bool ready=sqi_fusion_init();
#ifdef ESP_PLATFORM
    if(!ready) ESP_LOGE("SQI","%s allocation failed: %u bytes; quality unavailable",
        SQI_FUSION_PROTOCOL,(unsigned)sqi_fusion_workspace_bytes());
    else ESP_LOGI("SQI","protocol=%s window=10s hop=10s threshold=0.73 workspace=%u bytes; AF ungated",
        SQI_FUSION_PROTOCOL,(unsigned)sqi_fusion_workspace_bytes());
#else
    (void)ready;
#endif
}
ecg_sqi_result_t sqi_runtime_evaluate_window(const float *samples,
    const uint16_t *peaks,size_t count,uint32_t start_ms,uint32_t window_id)
{
    (void)start_ms; /* Local sample matching is safe across timestamp rollover. */
#ifdef ESP_PLATFORM
    int64_t begin=esp_timer_get_time();
#endif
    ecg_sqi_result_t r=unavailable(window_id);
    sqi_fusion_result_t f=sqi_fusion_evaluate(samples,peaks,count);
    r.bsqi=f.bsqi; r.template_match=f.template_match; r.fusion=f.fusion;
    if(isfinite(f.bsqi) && f.bsqi>=0.8f) r.rule_mask|=ECG_SQI_RULE_BSQI_PASS;
    if(isfinite(f.template_match)) {
        r.template_correlation_x1000=(int16_t)lroundf(1000.0f*f.template_match);
        if(f.template_match>=0.66f) r.rule_mask|=ECG_SQI_RULE_TEMPLATE_PASS;
    }
    /* Old RR checks are shadow diagnostics only, never a fusion gate.
     * Legacy evaluator has 32-peak capacity: above it these fields are unknown. */
    if(peaks && count>=3 && count<=32) {
        uint32_t ms[32]; bool sorted=true;
        for(size_t i=0;i<count;++i) {
            ms[i]=((uint32_t)peaks[i]*1000U+180U)/360U;
            if(peaks[i]>=3600 || (i && peaks[i]<=peaks[i-1])) sorted=false;
        }
        if(sorted) {
            sqi_orphanidou_result_t old=sqi_orphanidou_evaluate(ms,(uint8_t)count);
            r.heart_rate_bpm=old.heart_rate_bpm;
            r.max_rr_ms=old.max_rr_ms>UINT16_MAX?UINT16_MAX:(uint16_t)old.max_rr_ms;
            r.rr_ratio_x1000=(uint16_t)fminf(65535.0f,old.rr_ratio*1000.0f+0.5f);
            if(old.heart_rate_passed)r.rule_mask|=ECG_SQI_RULE_HR_PASS;
            if(old.max_rr_passed)r.rule_mask|=ECG_SQI_RULE_MAX_RR_PASS;
            if(old.rr_ratio_passed)r.rule_mask|=ECG_SQI_RULE_RR_RATIO_PASS;
        }
    }
    if(isfinite(f.fusion)) {
        r.score=(uint8_t)lroundf(100.0f*fminf(1.0f,fmaxf(0.0f,f.fusion)));
        r.status=f.fusion>=SQI_FUSION_THRESHOLD?ECG_SQI_USABLE:ECG_SQI_UNUSABLE;
        if(r.status==ECG_SQI_USABLE)r.rule_mask|=ECG_SQI_RULE_FUSION_PASS;
    }
#ifdef ESP_PLATFORM
    r.finalize_us=(uint32_t)(esp_timer_get_time()-begin);
#ifdef DEBUG
    ESP_LOGW("SQI","window=%lu primary=%u secondary=%u bsqi=%.4f template=%.4f fusion=%.4f status=%u compute_us=%lu",
        (unsigned long)window_id,(unsigned)count,(unsigned)f.secondary_peaks,
        (double)f.bsqi,(double)f.template_match,(double)f.fusion,(unsigned)r.status,(unsigned long)r.finalize_us);
#endif
#endif
    latest=r; return latest;
}
