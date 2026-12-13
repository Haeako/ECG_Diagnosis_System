"""Assemble contiguous 10-second windows at a 2-second hop, sampled at 360 Hz."""
import math


class LiveSQIWindow:
    def __init__(self):
        self.token=None;self.reset()

    def reset(self):
        self.samples=[];self.next_index=None;self.start_index=None
        self.timestamps=[]
        self.start_us=None;self.last_us=None

    def accept(self,message,token):
        if token!=self.token:
            self.reset();self.token=token
        if message.get('sample_rate_hz')!=360 or message.get('amplitude_unit')!='adc_counts':
            self.reset();return []
        index=message.get('sample_index')
        samples=message.get('samples',[])
        if not isinstance(index,int):
            self.reset();return []
        if message.get('missing_samples') or (self.next_index is not None and index!=self.next_index):
            self.reset()
        completed=[]
        for offset,sample in enumerate(samples):
            value=sample.get('v');us=sample.get('scheduled_us')
            if not isinstance(value,(int,float)) or not math.isfinite(value) or not isinstance(us,int):
                self.reset();return []
            if self.last_us is not None and not 2777<=us-self.last_us<=2778:
                self.reset()
            if not self.samples:
                self.start_index=index+offset;self.start_us=us
            self.samples.append(value);self.timestamps.append(us);self.last_us=us
            if len(self.samples)==3600:
                completed.append(dict(samples=self.samples,sample_rate_hz=360,amplitude_unit='adc_counts',
                    sample_start_index=self.start_index,sample_end_index=index+offset,
                    window_start_us=self.start_us,window_end_us=us))
                self.samples=self.samples[720:];self.timestamps=self.timestamps[720:]
                self.start_index+=720;self.start_us=self.timestamps[0]
        self.next_index=index+len(samples)
        return completed
