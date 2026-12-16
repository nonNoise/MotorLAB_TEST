from copy import deepcopy

import pytest

from motorlab.hardware import failure_class
from motorlab.models import MODELS,active_model
from motorlab.reference import for_report, compare, acceleration


def test_pv_reference_not_csp_settings():
    ref=for_report(active_model())
    assert ref["current_mode"]==8 and not ref["direct_comparison"] and not ref["for_motion"]
    d=ref["evidence"]
    assert d["conditions"]["mode"]==3 and d["conditions"]["characterization_speed_rpm"]==1500
    assert d["observed_speed_rpm"]==6000 and d["physical_max_rpm"] is None
    assert not d["physical_limits_confirmed"] and not d["source"]["raw_waveform_verified"]
    assert d["conditions"]["deceleration_tolerance_percent"]==30
    for trial in d["series"].values():
        assert len(trial["rows"])==9
        assert [x["result"] for x in trial["rows"]]==["PASS"]*7+["RETRY","TRACKING_LIMIT"]
    a,b,c=ref["measured"].values()
    assert a["max_pass"]["value"]==6099014.2152 and a["nonpass_peak"]["value"]==10577642.3307
    assert b["max_pass"]["value"]==5826862.2943 and b["nonpass_peak"]["value"]==9510494.0901
    assert a["converted"]["rad_s2"]==pytest.approx(3832.12365)
    assert b["converted"]["rad_s2"]==pytest.approx(3661.12555545)
    assert c["max_pass"]["value"]==3894.0598
    assert ref["calculated"]["characterization_speed_pulse_s"]==250000
    nominal=ref["calculated"]["nominal_simulation_only"]
    assert nominal["acceleration"]["rad_s2"]==pytest.approx(3769.9112)
    assert nominal["deceleration"]["rad_s2"]==pytest.approx(3644.2475)
    assert acceleration(None,"pulse/s²",10000) is None


def test_compatibility():
    base=for_report(active_model())["evidence"]
    trial=deepcopy(base)
    trial["conditions"]["load_condition"]="inertial"
    trial["conditions"]["deceleration_tolerance_percent"]=10
    out=compare(base,trial)["max_pass_change_percent"]
    assert out["acceleration"]==0 and out["deceleration"] is None
    trial["conditions"]["characterization_speed_rpm"]=3000
    with pytest.raises(ValueError):
        compare(base,trial)


@pytest.mark.parametrize("exit_code,name",[(11,"CYCLE_OVERRUN"),(12,"COMMUNICATION_ERROR"),
                                           (70,"STOP_UNCONFIRMED"),(14,"GUARD_LIMIT")])
def test_no_tracking_limit_on_trip(exit_code,name):
    assert failure_class(exit_code,False)==name
