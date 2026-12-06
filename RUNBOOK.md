# Runbook — Home Ops Analyst

Szybka ściągawka operacyjna do zarządzania kontenerami (`home-ops-collector`, `home-ops-agent`), logami, konfiguracją i bazą danych.

---

## 1. Zarządzanie kontenerami (Docker Compose)

Wszystkie komendy uruchamiaj w katalogu głównym projektu (tam gdzie jest `compose.yaml`).

```bash
# Uruchomienie obu kontenerów w tle
docker compose up -d

# Status kontenerów i wystawionych portów
docker compose ps

# Zatrzymanie i usunięcie kontenerów (dane w wolumenie ./data zostają)
docker compose down

# Restart pojedynczego serwisu (NIE przeładowuje zmian z .env!)
docker compose restart agent
```

### Po zmianie `.env`
Samo `restart` nie wczyta nowych zmiennych środowiskowych — trzeba odtworzyć kontener:

```bash
# Przeładowanie .env dla samego agenta
docker compose up -d --force-recreate agent

# Przeładowanie .env dla obu serwisów
docker compose up -d --force-recreate
```

### Po zmianie kodu lub zależności (`pyproject.toml` / `Dockerfile`)
```bash
# Przebudowa obrazu i restart kontenerów
docker compose up -d --build
```

---

## 2. Logi i diagnostyka

```bash
# Logi na żywo dla obu serwisów
docker compose logs -f

# Logi na żywo tylko dla agenta (ostatnie 100 linii)
docker compose logs -f --tail=100 agent

# Logi na żywo tylko dla kolektora fotowoltaiki
docker compose logs -f --tail=100 collector

# Logi z ostatnich 30 minut (bez śledzenia na żywo)
docker compose logs --since=30m agent
```

### Podgląd wnętrza kontenera
```bash
# Sprawdzenie zmiennych środowiskowych widocznych przez agenta
docker compose exec agent env

# Otwarcie shella w kontenerze agenta
docker compose exec agent sh
```

---

## 3. Dostęp do Web UI z sieci lokalnej (np. z telefonu)

Kontener `home-ops-agent` wystawia ADK Web UI na porcie **`8001`** hosta (`8001:8000`).

- **Po IP:**
  ```text
  http://<IP-hosta>:8001
  ```
  Adres IP hosta sprawdzisz komendą:
  ```bash
  hostname -I
  ```
- **Po nazwie mDNS (jeśli na hoście działa `avahi-daemon`):**
  ```text
  http://<nazwa-hosta>.local:8001
  ```
  Nazwę hosta sprawdzisz przez `hostname`.
- **Firewall (UFW):** jeśli strona nie odpowiada z telefonu, upewnij się, że port `8001` jest otwarty:
  ```bash
  sudo ufw allow 8001/tcp
  ```

---

## 4. Baza danych SQLite (`data/home_ops.db`)

Kolektor i agent współdzielą bazę przez wolumen `${HOST_DATA_DIR:-./data}:/app/data`.

```bash
# Szybkie sprawdzenie ostatnich rekordów (skrypt pomocniczy)
./run_query_db.sh

# Albo bezpośrednio przez sqlite3 (ostatnie 5 pomiarów)
sqlite3 data/home_ops.db "SELECT timestamp, pv_power_w, battery_soc_pct, grid_power_w FROM solar_metrics ORDER BY timestamp DESC LIMIT 5;"
```

---

## 5. Testy, ewaluacja i modele (lokalnie przez `uv`)

```bash
# Testy jednostkowe
uv run pytest

# Ewaluacja agenta (ADK eval)
./run_eval.sh

# Sprawdzenie dostępnych modeli
./run_check_models.sh
```

---

## 6. Kolektory batchowe (`cron` + `docker compose exec -T`)

Rzadkie kolektory batchowe (jak `scripts/collect_weather.py`) uruchamiamy wewnątrz już działającego kontenera `collector` — dzięki temu używają tej samej ścieżki `DB_PATH=/app/data/home_ops.db` z `.env` i unikają błędu `sqlite3.OperationalError: attempt to write a readonly database` (kontener domyślnie tworzy plik `home_ops.db` jako `root:root`).

### Jednorazowy backfill (np. 14 dni historii pogody + ceny PSE RCE)
```bash
docker compose exec collector python scripts/collect_weather.py
docker compose exec collector python scripts/collect_pse.py
```

### Harmonogram `cron` na malince (`crontab -e`)
```cron
# Pogoda i nasłonecznienie (Open-Meteo) — co godzinę, 5 min po pełnej godzinie
5 * * * * cd /home/jarek/projects/home-ops-analyst && docker compose exec -T collector python scripts/collect_weather.py --past-days 2 --forecast-days 2 >> /home/jarek/data/home-ops-analyst/weather_cron.log 2>&1

# Ceny rynkowe energii RCE (PSE) — raz dziennie o 14:30 (po publikacji cen na jutro)
30 14 * * * cd /home/jarek/projects/home-ops-analyst && docker compose exec -T collector python scripts/collect_pse.py >> /home/jarek/data/home-ops-analyst/pse_cron.log 2>&1
```

### Weryfikacja logów crona
```bash
tail -n 20 /home/jarek/data/home-ops-analyst/weather_cron.log
tail -n 20 /home/jarek/data/home-ops-analyst/pse_cron.log
```

---

## 7. Sterowanie falownikiem Solplanet (`v2.0.0` — Human-in-the-Loop)

Zapis harmonogramu do falownika (`POST /setting.cgi`) jest **domyślnie wyłączony** przez kill-switch w `.env`:

```env
SOLPLANET_WRITE_ENABLED=false
```

### Włączenie trybu produkcyjnego (zapis na falownik po ręcznym zatwierdzeniu w UI)
1. Ustaw w `.env` na malince:
   ```env
   SOLPLANET_WRITE_ENABLED=true
   ```
2. Przeładuj zmienne środowiskowe kontenera `agent` (samo `restart` nie wystarczy!):
   ```bash
   docker compose up -d --force-recreate agent
   ```
3. Każdy zapis nadal wymaga **jawnego kliknięcia Approve w ADK Web UI** (`adk_request_confirmation`) i podlega twardej ochronie EEPROM (maks. 1 zapis na godzinę) oraz limitom mocy (`Pin <= 9000 W`, `Pout <= 5000 W`).
4. Aby natychmiast wrócić do trybu bezpiecznego (dry-run), ustaw `SOLPLANET_WRITE_ENABLED=false` i powtórz `docker compose up -d --force-recreate agent`.
