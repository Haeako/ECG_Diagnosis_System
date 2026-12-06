"""Execute the production SQI C code, including the borrowed-window path."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class SQIFirmware(unittest.TestCase):
    def test_rules_and_borrowed_window_equivalence(self):
        compiler = shutil.which('gcc')
        if not compiler:
            self.skipTest('Host C compiler unavailable')
        source = ROOT/'firmware_ws/main/components/sqi_gate'
        harness = r"""
#include <assert.h>
#include <math.h>
#include <stdint.h>
#include <string.h>
#include "sqi_runtime.h"
#include "sqi_orphanidou.h"
#include "sqi_template_matching.h"
static int16_t raw[3600];
static float normalized[3600], original[3600];
static uint32_t times[9];
static uint16_t peaks[9];
int main(void) {
    uint32_t regular[]={0,1000,2000,3000,4000};
    sqi_orphanidou_result_t rule=sqi_orphanidou_evaluate(regular,5);
    assert(rule.passed && rule.heart_rate_passed && rule.max_rr_passed && rule.rr_ratio_passed);
    assert(rule.heart_rate_bpm==60 && rule.median_rr_ms==1000);
    uint32_t fast[]={0,200,400,600};
    rule=sqi_orphanidou_evaluate(fast,4);
    assert(!rule.passed && !rule.heart_rate_passed && rule.max_rr_passed && rule.rr_ratio_passed);
    uint32_t variable[]={0,500,1000,2200,2700};
    rule=sqi_orphanidou_evaluate(variable,5);
    assert(!rule.passed && rule.heart_rate_passed && rule.max_rr_passed && !rule.rr_ratio_passed);
    uint32_t pause[]={0,1000,2000,5100,6100,7100,8100};
    rule=sqi_orphanidou_evaluate(pause,7);
    assert(!rule.passed && rule.heart_rate_passed && !rule.max_rr_passed);
    uint32_t ratio_boundary[]={0,500,1600,2100};
    rule=sqi_orphanidou_evaluate(ratio_boundary,4);
    assert(!rule.passed && !rule.rr_ratio_passed);
    uint32_t duplicate[]={0,1000,1000};
    assert(!sqi_orphanidou_evaluate(duplicate,3).passed);
    assert(!sqi_orphanidou_evaluate(NULL,3).passed);
    uint32_t wrapped[]={UINT32_MAX-1499,UINT32_MAX-499,500,1500};
    assert(sqi_orphanidou_evaluate(wrapped,4).passed);
    for(unsigned i=0;i<3600;i++) {
        raw[i]=(int16_t)(2000*sin(6.283185307179586*i/360.0));
        normalized[i]=raw[i]/200.0f;
    }
    memcpy(original,normalized,sizeof(original));
    for(unsigned i=0;i<9;i++) {peaks[i]=(i+1)*360;times[i]=(i+1)*1000;}
    float old=sqi_template_average_correlation(raw,3600,360,times,9,0,1000);
    float borrowed=sqi_template_average_correlation_f32(normalized,3600,360,times,9,0,1000);
    assert(isfinite(old) && fabsf(old-borrowed)<1e-6f && borrowed>.99f);
    ecg_sqi_result_t result=sqi_runtime_evaluate_window(normalized,peaks,9,0,42);
    assert(result.status==ECG_SQI_USABLE && result.score>=99 && result.rule_mask==15 && result.window_id==42);
    assert(memcmp(original,normalized,sizeof(original))==0);
    result=sqi_runtime_evaluate_window(normalized,peaks,9,UINT32_MAX-5000,43);
    assert(result.status==ECG_SQI_USABLE);
    /* Irregular samples exercise equivalence beyond a perfect template. */
    for(unsigned i=0;i<3600;i++) {
        raw[i]=(int16_t)(((i*7919U+17U)%65536U)-32768);
        normalized[i]=raw[i]/200.0f;
    }
    old=sqi_template_average_correlation(raw,3600,360,times,9,0,1000);
    borrowed=sqi_template_average_correlation_f32(normalized,3600,360,times,9,0,1000);
    assert(isfinite(old) && fabsf(old-borrowed)<1e-6f);
    memset(normalized,0,sizeof(normalized));
    assert(sqi_runtime_evaluate_window(normalized,peaks,9,0,1).status==ECG_SQI_UNUSABLE);
    normalized[100]=NAN;
    assert(sqi_runtime_evaluate_window(normalized,peaks,9,0,1).status==ECG_SQI_UNUSABLE);
    assert(isnan(sqi_template_average_correlation_f32(normalized,3600,360,times,9,0,1000)));
    peaks[1]=peaks[0];
    assert(sqi_runtime_evaluate_window(original,peaks,9,0,1).status==ECG_SQI_UNUSABLE);
    assert(sqi_runtime_evaluate_window(original,peaks,2,0,1).status==ECG_SQI_UNUSABLE);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as folder:
            folder=Path(folder);test=folder/'sqi_test.c';binary=folder/'sqi_test.exe'
            test.write_text(harness,encoding='utf-8')
            subprocess.run([compiler,'-std=c11','-O2','-Wall','-Wextra','-Werror',
                            '-I',str(source),str(test),str(source/'sqi_runtime.c'),
                            str(source/'sqi_orphanidou.c'),str(source/'sqi_template_matching.c'),
                            '-lm','-o',str(binary)],check=True,capture_output=True,text=True)
            subprocess.run([str(binary)],check=True,capture_output=True,text=True)


if __name__=='__main__':unittest.main()
