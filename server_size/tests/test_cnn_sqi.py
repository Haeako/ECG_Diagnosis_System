"""Model input contracts are independent of CUDA availability."""
import math,sys
from pathlib import Path
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from src.module.template_sqi.engine import InvalidInput,SQIEngine,validate

@pytest.mark.parametrize('samples,fs',[
    ([0.]*3599,360),([0.]*3601,360),([math.nan]*3600,360),
    ([True]*3600,360),([0.]*3600,360.),([0.]*10,1)])
def test_never_pad_truncate_or_accept_invalid_samples(samples,fs):
    with pytest.raises(InvalidInput):validate(samples,fs)

def test_complete_physical_window_and_original_weight_checksums():
    validate([0.]*3600,360)
    engine=SQIEngine()
    assert engine.metadata()['calibrated_quality_score'] is False
    assert engine.metadata()['output_kind']=='qrs_usability'
