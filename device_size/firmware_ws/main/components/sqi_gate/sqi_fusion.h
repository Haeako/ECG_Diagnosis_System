#ifndef SQI_FUSION_H
#define SQI_FUSION_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define SQI_FUSION_THRESHOLD 0.73f
#define SQI_FUSION_PROTOCOL "bsqi_templatematch_native_v1"
typedef struct { float bsqi, template_match, fusion; size_t secondary_peaks; } sqi_fusion_result_t;
bool sqi_fusion_init(void);
size_t sqi_fusion_workspace_bytes(void);
/* Normalized notch waveform: exactly 3600 samples at 360Hz; sorted local peaks. */
sqi_fusion_result_t sqi_fusion_evaluate(const float *samples, const uint16_t *peaks, size_t count);
/* Raw float Pearson template score; no HR/RR plausibility rejection. */
float sqi_fusion_template(const float *samples, const uint16_t *peaks, size_t count);
#endif
