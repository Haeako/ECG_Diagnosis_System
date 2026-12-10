#include "sqi_fusion.h"
#include "sqi_bsqi.h"
#include "sqi_xqrs.h"
#include <math.h>
#include <stdlib.h>
#include <string.h>
#ifdef ESP_PLATFORM
#include "esp_heap_caps.h"
#endif

typedef struct {
    sqi_xqrs_workspace_t xqrs;
    /* XQRS resampling and template formation are sequential; reuse storage. */
    union { float secondary[2500]; float templ[3600]; } work;
    uint16_t secondary_peaks[SQI_XQRS_MAX_PEAKS];
    uint16_t rr[SQI_BSQI_MAX_PEAKS];
    sqi_bsqi_state_t agreement;
} fusion_workspace_t;
static fusion_workspace_t *workspace;

size_t sqi_fusion_workspace_bytes(void) { return sizeof(fusion_workspace_t); }
bool sqi_fusion_init(void)
{
    if (workspace) return true;
#ifdef ESP_PLATFORM
    workspace = heap_caps_calloc(1, sizeof(*workspace), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
#else
    workspace = calloc(1, sizeof(*workspace));
#endif
    return workspace != NULL;
}

static bool valid_peaks(const uint16_t *p, size_t count)
{
    if (!p || count < 3 || count > SQI_BSQI_MAX_PEAKS) return false;
    for (size_t i=0; i<count; ++i)
        if (p[i]>=3600 || (i && p[i]<=p[i-1])) return false;
    return true;
}

float sqi_fusion_template(const float *x, const uint16_t *p, size_t count)
{
    if (!workspace || !x || !valid_peaks(p,count)) return NAN;
    for(size_t i=0;i<3600;++i) if(!isfinite(x[i])) return NAN;
    for(size_t i=1;i<count;++i) {
        uint16_t v=p[i]-p[i-1]; size_t j=i-1;
        while(j && workspace->rr[j-1]>v) {workspace->rr[j]=workspace->rr[j-1];--j;}
        workspace->rr[j]=v;
    }
    size_t nrr=count-1;
    size_t width=nrr%2 ? workspace->rr[nrr/2] :
        ((size_t)workspace->rr[nrr/2-1]+workspace->rr[nrr/2])/2;
    if(width<2 || width>3600) return NAN;
    size_t left=width/2, right=width-left, valid=0;
    float *t=workspace->work.templ;
    memset(t,0,width*sizeof(*t));
    for(size_t b=0;b<count;++b) {
        if(p[b]<left || p[b]+right>3600) continue;
        size_t start=p[b]-left;
        for(size_t j=0;j<width;++j) t[j]+=x[start+j];
        ++valid;
    }
    if(valid<3) return NAN;
    double tm=0;
    for(size_t j=0;j<width;++j) {t[j]/=(float)valid;tm+=t[j];}
    tm/=(double)width;
    double te=0;
    for(size_t j=0;j<width;++j) {double d=t[j]-tm;te+=d*d;}
    if(te<=0) return NAN;
    double total=0;
    for(size_t b=0;b<count;++b) {
        if(p[b]<left || p[b]+right>3600) continue;
        size_t start=p[b]-left; double mean=0,energy=0,cov=0;
        for(size_t j=0;j<width;++j) mean+=x[start+j];
        mean/=(double)width;
        for(size_t j=0;j<width;++j) {double d=x[start+j]-mean;energy+=d*d;cov+=d*(t[j]-tm);}
        if(energy<=0) return NAN;
        total+=cov/sqrt(energy*te);
    }
    float score=(float)(total/(double)valid);
    return fminf(1.0f,fmaxf(-1.0f,score));
}

sqi_fusion_result_t sqi_fusion_evaluate(const float *x,const uint16_t *p,size_t count)
{
    sqi_fusion_result_t result={.bsqi=NAN,.template_match=NAN,.fusion=NAN};
    if(!workspace || !x || !valid_peaks(p,count)) return result;
    for(size_t i=0;i<3600;++i) if(!isfinite(x[i])) return result;
    /* 360 -> 250 Hz linear interpolation; no unavailable future halo. */
    for(size_t i=0;i<2500;++i) {
        size_t numerator=i*36, j=numerator/25;
        float f=(float)(numerator%25)/25.0f;
        workspace->work.secondary[i]=x[j]+f*(x[j+1]-x[j]);
    }
    size_t ns=sqi_xqrs_detect_250(workspace->work.secondary,2500,
        workspace->secondary_peaks,SQI_XQRS_MAX_PEAKS,&workspace->xqrs);
    result.secondary_peaks=ns;
    sqi_bsqi_reset(&workspace->agreement);
    for(size_t i=0;i<count;++i)
        sqi_bsqi_push_primary(&workspace->agreement,((uint32_t)p[i]*1000U+180U)/360U);
    for(size_t i=0;i<ns;++i)
        sqi_bsqi_push_secondary(&workspace->agreement,(uint32_t)workspace->secondary_peaks[i]*4U);
    result.bsqi=sqi_bsqi_finalize(&workspace->agreement,50U);
    result.template_match=sqi_fusion_template(x,p,count);
    if(isfinite(result.bsqi) && isfinite(result.template_match))
        result.fusion=0.5f*(result.bsqi+result.template_match);
    return result;
}
