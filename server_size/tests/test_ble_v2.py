import struct
import pytest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.gateway.edge_gateway import PacketDecoder

def test_full_rate_v2_gap_and_partial_flush():
    d=PacketDecoder()
    def packet(index,count,time):return struct.pack('<BBBBII4h',2,1,count,0,index,time,10,20,30,40)
    a=d.decode(packet(0,4,100))
    assert len(a['samples'])==4 and a['period_ms']==2.778
    assert a['missing_samples']==0
    b=d.decode(packet(6,2,117))
    assert b['missing_samples']==2 and len(b['samples'])==2
    with pytest.raises(ValueError):d.decode(packet(6,2,117))

def test_negotiated_mtu_batch_and_partial_tail():
    d=PacketDecoder()
    a=struct.pack('<BBBBII32h',2,1,32,0,0,1000,*range(32))
    assert len(a)==76 and len(d.decode(a)['samples'])==32
    b=struct.pack('<BBBBIIh',2,1,1,0,32,1089,-44)
    decoded=d.decode(b)
    assert decoded['missing_samples']==0 and decoded['samples'][0]['v']==-44
    with pytest.raises(ValueError):d.decode(a[:20])

def test_v4_rational_microsecond_timing_crosses_fraction_phase():
    d=PacketDecoder();start=90000000001
    packet=struct.pack('<BBBBIQ3h',4,1,3,1,7,start,10,20,30)
    result=d.decode(packet)
    assert [x['scheduled_us'] for x in result['samples']]==[start,start+2778,start+5555]
    assert result['timestamp_kind']=='scheduled_sample_grid_us'

def test_v5_peak_keeps_microseconds():
    d=PacketDecoder()
    packet=struct.pack('<BBBBQHHBBHHH',5,2,1,15,90000012345,60,1000,90,1,5000,10000,1)
    result=d.decode(packet)
    assert result['t_us']==90000012345 and result['timestamp_kind']=='scheduled_sample_grid_us'


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__]))
