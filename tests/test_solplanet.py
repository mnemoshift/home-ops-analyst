import time
from types import SimpleNamespace

import pytest

from home_ops_analyst.callbacks import solplanet_write_guardrail
from home_ops_analyst.solplanet import (
    ScheduleSlot,
    build_discharge_slots_for_hours,
    decode_slot,
    encode_slot,
    fetch_inverter_state,
    pack_day_slots,
    validate_define_payload,
)


def test_slot_bit_packing_roundtrip_matches_real_inverter() -> None:
    # Realny odczyt z Twojego ASW10kH-T3: Sun[0] = 100724739 -> 06:00, 240 min, mode=3
    slot = decode_slot(100724739)
    assert slot == ScheduleSlot(start_hour=6, start_min=0, duration_min=240, mode_code=3)
    assert encode_slot(slot) == 100724739
    assert decode_slot(0) is None


def test_build_discharge_slots_splits_blocks_over_240_min() -> None:
    # 6 ciągłych godzin (06:00-12:00 = 360 min) musi rozbić się na 240 min + 120 min
    slots = build_discharge_slots_for_hours([6, 7, 8, 9, 10, 11], mode_code=3)
    assert len(slots) == 2
    assert slots[0] == ScheduleSlot(6, 0, 240, 3)
    assert slots[1] == ScheduleSlot(10, 0, 120, 3)
    assert len(pack_day_slots(slots)) == 6


def test_validate_define_payload_rejects_excessive_power() -> None:
    bad_payload = {
        "device": 4,
        "action": "setdefine",
        "value": {
            "Pin": 15000,
            "Pout": 4000,
            **{d: [0] * 6 for d in ("Mon", "Tus", "Wen", "Thu", "Fri", "Sat", "Sun")},
        },
    }
    with pytest.raises(ValueError, match="Pin=15000W"):
        validate_define_payload(bad_payload)


def test_guardrail_blocks_when_kill_switch_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLPLANET_WRITE_ENABLED", "false")
    tool = SimpleNamespace(name="apply_solplanet_schedule")
    ctx = SimpleNamespace(state={}, tool_confirmation=SimpleNamespace(confirmed=True))
    res = solplanet_write_guardrail(tool, {}, ctx)  # type: ignore[arg-type]
    assert res is not None
    assert res["status"] == "blocked"
    assert "kill-switch" in res["reason"]


def test_guardrail_enforces_eeprom_cooldown(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLPLANET_WRITE_ENABLED", "true")
    tool = SimpleNamespace(name="apply_solplanet_schedule")
    ctx = SimpleNamespace(
        state={"last_solplanet_write_ts": time.time() - 60},
        tool_confirmation=SimpleNamespace(confirmed=True),
    )
    res = solplanet_write_guardrail(tool, {}, ctx)  # type: ignore[arg-type]
    assert res is not None
    assert res["status"] == "blocked"
    assert "EEPROM" in res["reason"]


def test_fetch_inverter_state_requires_solplanet_sn(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOLPLANET_SN", "")
    with pytest.raises(ValueError, match="SOLPLANET_SN is not set"):
        fetch_inverter_state()
