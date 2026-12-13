import {describe,it,expect,vi} from 'vitest';
import {ECGStore,afScreening,type EventPacket} from './model';

const event:EventPacket={v:1,type:'event',source:'ble',epoch:1,received_utc:'test',t:1000,
  flags:0x61,r_peak:true,bpm:75,rr_ms:800,bpm_raw:75,rr_raw:800,sqi_score:95,sqi_status:1,
  sqi_rule_mask:15,af_probability_raw:.12,af_valid:true,af_score:2448,af_event_id:0,af:'negative'};

describe('current device telemetry',()=>{
  it('keeps backdated QRS telemetry fresh by arrival and expires without new events',()=>{
    const clock=vi.spyOn(performance,'now').mockReturnValue(1000);
    try {
      const store=new ECGStore();
      store.ingest({v:1,type:'waveform',source:'ble',epoch:1,received_utc:'test',sequence:0,
        period_ms:1000/360,missing_packets:0,samples:[{t:10000,v:1}]});
      store.ingest(event); // R peak is 9 seconds behind waveform; just received.
      expect(store.telemetryFresh()).toBe(true);expect(store.latestEvent()?.t).toBe(1000);
      clock.mockReturnValue(16001);expect(store.telemetryFresh()).toBe(false);
      store.ingest({...event,t:2000});expect(store.telemetryFresh()).toBe(true);
      store.clear();expect(store.telemetryFresh()).toBe(false);
    } finally {clock.mockRestore();}
  });
  it('distinguishes valid negative, insufficient data and legacy unknown',()=>{
    expect(afScreening(event).label).toBe('No AF flag');
    expect(afScreening({...event,af_valid:false}).label).toBe('Insufficient data');
    expect(afScreening({...event,af_valid:null,af:'unknown'}).label).toBe('Unknown');
    expect(afScreening({...event,af:'suspected',sqi_status:0}).label).toBe('Suspected');
  });
});
