import os
from dataclasses import dataclass
from typing import Any

import httpx

SOLPLANET_HOST = os.getenv("SOLPLANET_HOST", "http://192.168.200.200:8484")
SOLPLANET_SN = os.getenv("SOLPLANET_SN", "")

# Dokładne klucze z firmware ASW10kH-T3 (uwaga na literówki Tus / Wen!)
WEEKDAY_TO_SOLPLANET_KEY: dict[int, str] = {
    0: "Mon",
    1: "Tus",
    2: "Wen",
    3: "Thu",
    4: "Fri",
    5: "Sat",
    6: "Sun",
}

MODE_CODE_LABELS: dict[int, str] = {
    3: "discharge",
}

WORK_MODE_LABELS: dict[int, str] = {
    2: "self_consumption",
    3: "reserve_backup",
    4: "custom_schedule",
    5: "time_of_use",
}

MAX_SLOT_DURATION_MIN = 240
MAX_SLOTS_PER_DAY = 6


@dataclass(frozen=True, slots=True)
class ScheduleSlot:
    start_hour: int
    start_min: int
    duration_min: int
    mode_code: int

    def to_dict(self) -> dict[str, Any]:
        end_total = self.start_hour * 60 + self.start_min + self.duration_min
        end_h, end_m = divmod(end_total, 60)
        return {
            "start": f"{self.start_hour:02d}:{self.start_min:02d}",
            "end": f"{end_h % 24:02d}:{end_m:02d}",
            "duration_min": self.duration_min,
            "mode_code": self.mode_code,
            "mode": MODE_CODE_LABELS.get(self.mode_code, f"unknown_{self.mode_code}"),
        }


def decode_slot(raw: int) -> ScheduleSlot | None:
    if raw == 0:
        return None
    return ScheduleSlot(
        start_hour=(raw >> 24) & 0xFF,
        start_min=(raw >> 16) & 0xFF,
        duration_min=(raw >> 8) & 0xFF,
        mode_code=raw & 0xFF,
    )


def encode_slot(slot: ScheduleSlot) -> int:
    if not (0 <= slot.start_hour <= 23 and 0 <= slot.start_min <= 59):
        raise ValueError(f"Invalid start time: {slot.start_hour:02d}:{slot.start_min:02d}")
    if not (1 <= slot.duration_min <= 255):
        raise ValueError(f"duration_min must fit in 1 byte (1..255), got {slot.duration_min}")
    return (
        (slot.start_hour << 24)
        | (slot.start_min << 16)
        | (slot.duration_min << 8)
        | (slot.mode_code & 0xFF)
    )


def pack_day_slots(slots: list[ScheduleSlot]) -> list[int]:
    if len(slots) > MAX_SLOTS_PER_DAY:
        raise ValueError(f"Solplanet supports at most {MAX_SLOTS_PER_DAY} slots per day")
    encoded = [encode_slot(s) for s in slots]
    return encoded + [0] * (MAX_SLOTS_PER_DAY - len(encoded))


def build_discharge_slots_for_hours(hours: list[int], mode_code: int = 3) -> list[ScheduleSlot]:
    """Merge sorted local hours (e.g. [6, 7, 8, 9]) into Solplanet slots <= 240 min each."""
    if not hours:
        return []
    sorted_h = sorted(set(hours))
    ranges: list[tuple[int, int]] = []
    start = prev = sorted_h[0]
    for h in sorted_h[1:]:
        if h == prev + 1:
            prev = h
        else:
            ranges.append((start, prev + 1))
            start = prev = h
    ranges.append((start, prev + 1))

    slots: list[ScheduleSlot] = []
    for rng_start, rng_end in ranges:
        cur_min = rng_start * 60
        end_min = rng_end * 60
        while cur_min < end_min:
            chunk = min(MAX_SLOT_DURATION_MIN, end_min - cur_min)
            h, m = divmod(cur_min, 60)
            slots.append(ScheduleSlot(h, m, chunk, mode_code))
            cur_min += chunk
    return slots[:MAX_SLOTS_PER_DAY]


def fetch_inverter_state() -> dict[str, Any]:
    """Read-only fetch of battery mode (getdev.cgi) and custom schedule (getdefine.cgi)."""
    host = os.getenv("SOLPLANET_HOST", SOLPLANET_HOST).rstrip("/")
    sn = os.getenv("SOLPLANET_SN", SOLPLANET_SN).strip()
    if not sn:
        raise ValueError("SOLPLANET_SN is not set. Configure SOLPLANET_SN in .env.")
    with httpx.Client(timeout=5.0) as client:
        dev = client.get(f"{host}/getdev.cgi", params={"device": 4, "sn": sn})
        dev.raise_for_status()
        dev_json = dev.json()

        define = client.get(f"{host}/getdefine.cgi", params={"device": 4, "sn": sn})
        define.raise_for_status()
        define_json = define.json()

    decoded_days: dict[str, list[dict[str, Any]]] = {}
    for day_key in ("Mon", "Tus", "Wen", "Thu", "Fri", "Sat", "Sun"):
        raw_list = define_json.get(day_key, [])
        decoded_days[day_key] = [
            slot.to_dict() for raw in raw_list if (slot := decode_slot(int(raw))) is not None
        ]

    mod_r = int(dev_json.get("mod_r", -1))
    work_mode = WORK_MODE_LABELS.get(mod_r, f"unknown_{mod_r}")
    max_charge_soc = int(dev_json.get("charge_max", 100))
    # UWAGA: pole 'discharge_max' w firmware Solplanet to DOLNY próg zatrzymania rozładowania (min SoC),
    # czyli przy charge_max=100 i discharge_max=45 użyteczny zakres rozładowania wynosi 55% (100% -> 45%).
    min_discharge_soc = int(dev_json.get("discharge_max", 45))
    usable_soc_range = max(0, max_charge_soc - min_discharge_soc)
    battery_info = dev_json.get("battery") or {}
    capacity_wh = float(battery_info.get("capacity", 0) or 0)
    capacity_kwh = round(capacity_wh / 1000.0, 2) if capacity_wh > 0 else None
    usable_capacity_kwh = (
        round(capacity_kwh * (usable_soc_range / 100.0), 2) if capacity_kwh is not None else None
    )

    tou_visible = False
    visibility_note = (
        "Active mode is Time-of-Use (mod_r=5). Local HTTP API (getdefine.cgi) ONLY exposes "
        "Custom Mode (mod_r=4) slots and does NOT expose Time-of-Use (mod_r=5) slots. "
        "Do NOT assume the inverter has no TOU schedule based on custom_schedule."
        if mod_r == 5
        else "Active mode uses custom_schedule (mod_r=4) or a schedule-free mode."
    )

    return {
        "sn": sn,
        "mod_r": mod_r,
        "work_mode": work_mode,
        "max_charge_soc_pct": max_charge_soc,
        "min_discharge_soc_pct": min_discharge_soc,
        "usable_soc_range_pct": usable_soc_range,
        "battery_capacity_kwh": capacity_kwh,
        "usable_capacity_kwh": usable_capacity_kwh,
        "pin_w": define_json.get("Pin"),
        "pout_w": define_json.get("Pout"),
        "tou_schedule_visible": tou_visible,
        "schedule_visibility_note": visibility_note,
        "custom_schedule": decoded_days,
        "raw_define": define_json,
    }

MAX_PIN_W = 9000
MAX_POUT_W = 5000

def validate_define_payload(payload: dict[str, Any]) -> None:
    """Hard hardware safety bounds before any POST /setting.cgi."""
    if payload.get("device") != 4 or payload.get("action") != "setdefine":
        raise ValueError("Only device=4 action=setdefine is allowed.")
    val = payload.get("value", {})
    pin = int(val.get("Pin", 0))
    pout = int(val.get("Pout", 0))
    if not (0 <= pin <= MAX_PIN_W):
        raise ValueError(f"Pin={pin}W exceeds safety limit 0..{MAX_PIN_W}W.")
    if not (0 <= pout <= MAX_POUT_W):
        raise ValueError(f"Pout={pout}W exceeds safety limit 0..{MAX_POUT_W}W.")
    for day_key in ("Mon", "Tus", "Wen", "Thu", "Fri", "Sat", "Sun"):
        slots = val.get(day_key)
        if not isinstance(slots, list) or len(slots) != MAX_SLOTS_PER_DAY:
            raise ValueError(f"Invalid slots list for {day_key}: expected {MAX_SLOTS_PER_DAY} ints.")


def push_inverter_define(payload: dict[str, Any]) -> dict[str, Any]:
    """Write validated custom schedule payload to Solplanet POST /setting.cgi."""
    validate_define_payload(payload)
    host = os.getenv("SOLPLANET_HOST", SOLPLANET_HOST).rstrip("/")
    with httpx.Client(timeout=8.0) as client:
        resp = client.post(f"{host}/setting.cgi", json=payload)
        resp.raise_for_status()
        return resp.json() if resp.content else {"http_status": resp.status_code}