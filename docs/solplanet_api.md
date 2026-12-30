# Solplanet ASW10kH-T3 — Lokalne API LAN (port 8484) i tryby pracy baterii

Dokumentacja robocza oparta na realnych odczytach z falownika **`ASW10kH-T3`** (`192.168.200.200:8484`, `SN` przekazywany przez `SOLPLANET_SN` w `.env`, FW: `V610-05001-06.000`, bateria AISWEI 5× moduł = `12,81 kWh`).

---

## 1. Tryby pracy baterii w aplikacji Solplanet (`mod_r` w `getdev.cgi?device=4`)

| `mod_r` (szac./zweryfik.) | Nazwa w aplikacji Solplanet | Możliwości konfiguracji | Zastosowanie w Home Ops |
| :---: | :--- | :--- | :--- |
| `2` *(do potw.)* | **Tryb zużycia na potrzeby własne** | Brak harmonogramu. Priorytet: dom → magazyn → eksport do sieci. | Prosty tryb domyślny bez arbitrażu. |
| `3` *(do potw.)* | **Tryb mocy rezerwowej** | Brak harmonogramu. Trzyma rezerwę baterii na wypadek zaniku sieci. | Tylko przed zapowiadaną wichurą / awarią. |
| `4` *(do potw.)* | **Tryb niestandardowy (Custom)** | Limity mocy `Pin` (ładowanie, ob. `9000 W`) i `Pout` (rozładowanie, ob. `4000 W`) + do **6 slotów dziennie** (ładowanie / rozładowanie) na każdy dzień tygodnia. Odczyt: `getdefine.cgi`, zapis: `setting.cgi` (`setdefine`). | **Główny tryb pod automatyzację M4 (Aspekt 2 — wiosna/lato/jesień):** dynamiczne przesuwanie ładowania baterii z PV na dołek cen PSE RCE poprzez bloki „Rozładowywanie” w drogich godzinach RCE (eksport PV zamiast ładowania). |
| — | **Tryb pracy poza siecią (Off-grid)** | Brak ustawień (praca wyspowa). | Nieużywany. |
| `5` *(zweryfikowane na żywo)* | **Tryb kontroli podziału czasu (TOU)** | Priorytet (magazyn energii vs obciążenie) + okresy godzinowe: start, koniec, zezwól na ładowanie z sieci, moc rozładowania, docelowy SOC. | **Idealny pod Aspekt 1 (zima / G13):** stały harmonogram pod strefy Tauron G13 (ładowanie z sieci w Strefie 4 do np. 90% SOC, Priorytet obciążenia w szczycie `16:00–21:00` z rezerwą SOC 30%). |

---

## 2. Zweryfikowane endpointy odczytowe (GET, 100% read-only)

- `GET /getdev.cgi?device=2` — metadane falownika (`model: ASW10kH-T3`, `rate: 10000`, wersje FW).
- `GET /getdev.cgi?device=4&sn=<SN>` — aktywny tryb (`mod_r`), limity (`charge_max`, `discharge_max`), pojemność baterii (`capacity: 12810`).
- `GET /getdevdata.cgi?device=2|3|4&sn=<SN>` — bieżąca telemetria falownika (2), licznika (3), baterii (4).
- `GET /getdefine.cgi?device=4&sn=<SN>` — harmonogram **Trybu niestandardowego (`mod_r = 4`)**:
  > **Ważne (zweryfikowane na żywo na Ai-Dongle `V610-50064-09.000`, `protocol: V2.2`):** lokalne API HTTP na porcie `8484` **NIE posiada** endpointu do odczytu/zapisu slotów **Trybu 5 (`time_of_use`)** (`getschedule.cgi`, `gettou.cgi`, `getplan.cgi`, `gettouinfo.cgi` zwracają `404`). Sloty Trybu 5 zarządzane są przez aplikację/chmurę Solplanet. Dlatego `get_inverter_schedule()` jawnie zwraca `tou_schedule_visible: false` przy `mod_r = 5`.
  > **Uwaga na znaczenie pola `discharge_max` w `getdev.cgi?device=4`:** to **dolny próg zatrzymania rozładowania (min SoC)**, np. przy `charge_max=100` i `discharge_max=45` użyteczny zakres rozładowania wynosi `55%` (`100% -> 45%`, czyli ok. `7,05 kWh` z `12,81 kWh`). W `solplanet.py` mapujemy je jednoznacznie na `min_discharge_soc_pct` i `usable_soc_range_pct`.
  ```json
  {
    "Pin": 9000,
    "Pout": 4000,
    "Sun": [100724739, 0, 0, 0, 0, 0],
    "Mon": [100709379, 151041027, 0, 0, 0, 0],
    "Tus": [100724739, 167795203, 0, 0, 0, 0],
    "Wen": [100724739, 0, 0, 0, 0, 0],
    "Thu": [100724739, 167802883, 0, 0, 0, 0],
    "Fri": [117494275, 0, 0, 0, 0, 0],
    "Sat": [134263811, 0, 0, 0, 0, 0]
  }
  ```
  > **Uwaga na literówki w firmware Solplanet:** klucze dni to **`Tus`** i **`Wen`** (nie `Tue`/`Wed`).

---

## 3. Kodowanie bitowe slotów w `getdefine.cgi`

Każdy niezerowy slot to 32-bitowy `int`:

```python
slot = (start_hour << 24) | (start_min << 16) | (duration_min << 8) | mode_code
```

Dekodowanie:
```python
start_hour   = (slot >> 24) & 0xFF
start_min    = (slot >> 16) & 0xFF
duration_min = (slot >> 8)  & 0xFF
mode_code    = slot & 0xFF
```

- **`mode_code = 3`** — **zweryfikowane:** blok **Rozładowywanie (Discharge)** (używany w godzinach przedpołudniowych do eksportu PV przy wysokim RCE).
- **`mode_code` dla Ładowania (Charge)** — *do weryfikacji bezpiecznym odczytem po ustawieniu 1 testowego slotu ładowania w aplikacji (zwykle `1` lub `2`).*

---

## 4. Zasady bezpieczeństwa dla M4 (zapis przez `POST /setting.cgi`)

1. **Ochrona EEPROM:** maksymalnie 1 zapis na dobę (np. po 14:30 na kolejny dzień); twardy rate-limit w `before_tool_callback`.
2. **Twarde limity mocy i SOC:** `Pin <= 9000 W`, `Pout <= 5000 W`, `backup_soc_floor >= 20%`.
3. **Kill-switch:** domyślnie `SOLPLANET_WRITE_ENABLED=false` w `.env`.
4. **Human-in-the-Loop (Google ADK):** każdy zapis wymaga jawnego zatwierdzenia przez użytkownika (`tool_context.request_confirmation`) po obejrzeniu diffu „było → będzie”.
