# Home Ops Analyst (Google ADK — Projekt 1)

Lokalny agent analityczny (**Data & Ops Analyst**) zbudowany w **Google ADK (2.15+)**, podpięty do bazy **SQLite** z realnymi danymi operacyjnymi z domu (telemetria fotowoltaiki Solplanet, pogoda Open-Meteo, ceny eksportu PSE RCE oraz taryfa Tauron G13).

> **Masz inny falownik, inną taryfę albo inny model AI?**  
> Nie przepisuj kodu ręcznie. Traktuj to repozytorium jako architekturę referencyjną - zobacz **[BLUEPRINT.md](BLUEPRINT.md)**, gdzie znajdziesz gotowy Starter Prompt dla swojego agenta kodującego (Antigravity, Claude Code, OpenCode) oraz 6 niezmienników bezpieczeństwa do zachowania w Twojej wersji.

## Architektura i aktualny stan

- **Kolektory danych:**
  - `scripts/collect_solar.py` — ciągły kolektor (pętla) pobierający dane z lokalnego falownika/licznika/baterii Solplanet (`192.168.200.200:8484`), waliduje przez **Pydantic v2** i zapisuje do `solar_metrics`.
  - `scripts/collect_weather.py` — idempotentny kolektor batchowy (`UPSERT` w UTC) pobierający historię i 48h prognozy pogody/nasłonecznienia z **Open-Meteo** do tabeli `weather_hourly`.
  - `scripts/collect_pse.py` — idempotentny kolektor batchowy (`UPSERT` w UTC) pobierający 15-minutowe ceny **RCE** z publicznego API **PSE** (`api.raporty.pse.pl`) do tabeli `pse_rce_prices` (w PLN/MWh i PLN/kWh).
- **Konfiguracja taryfy:** `config/tariff_g13.json` — stawki brutto Tauron G13 (zweryfikowane z faktury 2026), harmonogram lato/zima (`resources/tauron_g13_schedule.png`) i sprawność baterii (`0.88`).
- **Agent ADK:** `home_ops_analyst/agent.py` (`LlmAgent`) + narzędzia w `home_ops_analyst/tools.py`:
  - `get_database_schema()` — odczyt schematu tabel SQLite.
  - `run_sql_query(query, tool_context)` — wykonuje `SELECT`, zapisuje pełny wynik do `tool_context.state["temp:last_query_rows"]`, a do LLM zwraca pełny wynik dla małych zapytań (≤25 wierszy) lub próbkę 3 wierszy.
  - `compute_column_stats(column_name, tool_context)` — liczy deterministyczne statystyki (`min`, `max`, `mean`, `median`, `stdev`) z `temp:last_query_rows`.
  - `compute_correlation(column_x, column_y, tool_context)` — liczy korelację Pearsona między dwiema kolumnami numerycznymi z `temp:last_query_rows`.
  - `evaluate_g13_arbitrage(...)` — deterministyczny kalkulator opłacalności arbitrażu G13 (uwzględniający sprawność baterii i sezon lato/zima z `config/tariff_g13.json`).
  - `build_daily_energy_plan(target_date, backup_soc_floor_pct)` — deterministyczny planer dobowy łączący G13 (import), Open-Meteo (PV) i PSE RCE (eksport) z osobnym planem dla baterii, PV i pompy ciepła/CWU.
  - `get_inverter_schedule()` / `preview_solplanet_schedule()` / `apply_solplanet_schedule()` — odczyt, podgląd (dry-run + diff) i bezpieczny zapis harmonogramu Trybu niestandardowego (`mod_r=4`) falownika **Solplanet ASW10kH-T3** z obowiązkowym **ADK Human-in-the-Loop (`request_confirmation`)** (`home_ops_analyst/solplanet.py`, opis API w [docs/solplanet_api.md](docs/solplanet_api.md)).
- **Guardrails:** `home_ops_analyst/callbacks.py` (`before_tool_callback=[sql_safety_guardrail, solplanet_write_guardrail]`):
  - `sql_safety_guardrail` — deterministycznie blokuje zapytania inne niż pojedynczy `SELECT`/`WITH` oraz zakazane słowa kluczowe (`DROP`, `DELETE`, `UPDATE`, `INSERT`, `ALTER`, itp.).
  - `solplanet_write_guardrail` — egzekwuje kill-switch `SOLPLANET_WRITE_ENABLED` (domyślnie `false`) oraz cooldown `3600 s` (ochrona pamięci EEPROM falownika).

## Dziennik decyzji architektonicznych (Decision Log)

| Data | Decyzja | Powód / Kontekst |
| :--- | :--- | :--- |
| 2026-11-23 | **Start od `solar_metrics` (Solplanet LAN)** | Realne dane z falownika/licznika/baterii (`device=2,3,4` na `192.168.200.200:8484`), znormalizowane do czytelnych kolumn z jednostkami w SQLite. |
| 2026-11-23 | **Przekazywanie danych przez `temp:` w `ToolContext.state`** | Unikanie zapychania promptu LLM surowymi wierszami SQL i eliminacja halucynacji arytmetycznych; prefiks `temp:` czyści bufor po zakończeniu tury. |
| 2026-11-24 | **Deterministyczny `before_tool_callback`** | Instrukcja w prompcie jest probabilistyczna; callback w Pythonie daje twardą gwarancję read-only (short-circuit przed dotknięciem SQLite). |
| 2026-11-29 | **Przejście na lokalną Ollamę przez `LiteLlm`** | Częste błędy `503 UNAVAILABLE` (high demand) w Google AI Studio spowalniały development. `LiteLlm` w ADK pozwala przełączać się między lokalną Ollamą (`ollama_chat/...`) a chmurowym Gemini bez zmiany logiki agenta. |
| 2026-12-01 | **Rozdzielenie na ADK 2.0 `Workflow` (`sql_analyst` → `report_formatter`)** | Łączenie `tools` i `output_schema` na jednym `LlmAgent` powodowało kolizję trybu JSON z tool callingiem w Ollamie/LiteLLM. Zamiast przestarzałego `SequentialAgent` użyliśmy grafowego `Workflow(edges=[(START, sql_analyst, report_formatter)])` z przekazywaniem danych przez `output_key` (`raw_analysis` → `latest_report`). |
| 2026-12-02 | **Powrót do pojedynczego `root_agent` na modelu 27B + `workflow.py` jako referencja** | Na silniejszym lokalnym modelu (`qwen38-abliterated:27b-q6k-64k`, `think: low`) pojedynczy `LlmAgent` poprawnie obsługuje `tools` + `output_schema` przez wbudowane narzędzie ADK `set_model_response`, eliminując „głuchy telefon” i dodatkowe wywołanie LLM. Wersję 2-agentowego `Workflow` zachowano w `home_ops_analyst/workflow.py`. |
| 2026-12-02 | **Ewaluacja `adk eval` z `match_type: IN_ORDER`** | Domyślny tryb `EXACT` odrzucał poprawne przebiegi z powodu wstrzykiwanego `set_model_response` oraz drobnych wariantów SQL (`WHERE ... IS NOT NULL`). Zastosowano `IN_ORDER` w `evals/test_config.json` i 5-przypadkowy Golden Dataset w `evals/home_ops.evalset.json`. |
| 2026-12-05 | **Milestone 1 (`v1.1.0`): `weather_hourly` (Open-Meteo) jako batch przez `docker compose exec -T`** | Dane godzinowe w UTC (`UPSERT` na `recorded_at PRIMARY KEY`) spójne z `solar_metrics`. Uruchamianie skryptów batchowych z `cron` wewnątrz działającego kontenera `collector` zachowuje jedno źródło prawdy (`DB_PATH=/app/data/home_ops.db`) i eliminuje konflikty uprawnień `root:root` vs host na SQLite. |
| 2026-12-05 | **Milestone 2 (`v1.2.0`): Ceny PSE RCE + konfiguracja Tauron G13 (`config/tariff_g13.json`)** | Dodano kolektor `scripts/collect_pse.py` (15-min RCE w PLN/MWh i PLN/kWh) oraz ustrukturyzowany plik `config/tariff_g13.json` z dokładnymi stawkami z faktury 2026 (0,6257 / 0,9048 / 1,4960 zł/kWh brutto) i narzędzie `evaluate_g13_arbitrage`. Wyłączono `output_schema` w trybie czatu dla czytelności Markdown i mniejszej latencji. |
| 2026-12-05 | **Milestone 3 (`v1.3.0`): Deterministyczny planer dobowy (`build_daily_energy_plan`)** | Przeniesienie logiki łączenia G13 (import), PSE RCE (eksport) i prognozy Open-Meteo do deterministycznego narzędzia w Pythonie + twarda reguła domenowa w `instruction` agenta (eliminuje mylenie RCE z G13). Pokryte unit testami (`tests/test_tools.py`). |
| 2026-12-06 | **Milestone 4 (`v2.0.0`): Sterowanie Solplanet ASW10kH-T3 + ADK Human-in-the-Loop (`request_confirmation`)** | Zdekodowano lokalne API `getdefine.cgi` / `setting.cgi` (6 slotów/dzień, kodowanie bitowe 32-bit, limit 240 min/slot). Zapis do falownika chroniony warstwowo: twarde limity mocy (`Pin <= 9000W`, `Pout <= 5000W`), ADK `request_confirmation`, kill-switch `SOLPLANET_WRITE_ENABLED=false` i cooldown EEPROM 1h w `before_tool_callback`. |

## Uruchamianie

Pełna ściągawka operacyjna (Docker Compose, logi, przeładowanie `.env`, dostęp z sieci lokalnej, baza SQLite): zobacz [RUNBOOK.md](RUNBOOK.md).

```bash
# Zbieranie danych z falownika w tle
uv run python scripts/collect_solar.py --interval 30 --count 0

# Uruchomienie ADK Web UI
uv run adk web
```

### Przełączanie modelu (`.env`)

- **Lokalna Ollama (przez LiteLLM):**
  ```env
  LLM_PROVIDER=ollama
  OLLAMA_MODEL=qwen3:14b-q4_K_M
  OLLAMA_API_BASE=http://localhost:11434
  ```
- **Google AI Studio (Gemini):**
  ```env
  LLM_PROVIDER=gemini
  GOOGLE_MODEL_NAME=gemini-2.5-flash
  GOOGLE_API_KEY=...
  ```

## Backlog (Wiosna / `v2.1+`)

1. **Dynamiczne przełączanie trybów pracy falownika (`mod_r = 4 ↔ 5`):**
   - Narzędzie `set_inverter_work_mode` (`POST /setting.cgi`, `action: "setbattery"`) chronione przez ADK HITL (`request_confirmation`) + guardrail EEPROM.
   - Automatyczny wybór strategii na kolejny dzień: **dni słoneczne** → `mod_r = 4` (Tryb niestandardowy + sloty `setdefine` pod dołek PSE RCE); **pochmurne dni robocze** → `mod_r = 5` (Tryb TOU z gotowym harmonogramem G13 `13:05–15:55` → `16:00–21:00`).
2. **Codzienny automat (cron `14:35`) + mobilny interfejs HITL:**
   - Uruchamianie planera codziennie po publikacji cen PSE RCE na jutro i wysyłanie podsumowania + diffu z przyciskami **Zatwierdź / Odrzuć** (np. Telegram Bot / Home Assistant) zamiast ręcznego wchodzenia w ADK Web UI.
3. **Koszt degradacji baterii w kalkulatorze:**
   - Dodanie parametru `battery_degradation_pln_kwh` (np. `0.33 zł/kWh` dla LFP 6000 cykli) do `config/tariff_g13.json` i `evaluate_g13_arbitrage`, aby deterministycznie odfiltrowywać nieopłacalne cykle (jak szczyt poranny G13).
4. **Telemetria pompy ciepła (Panasonic Aquarea 9kW):**
   - Podpięcie odczytów mocy/CWU/CO (np. HeishaMon) do osobnej tabeli w `home_ops.db` w celu pełnej weryfikacji oszczędności.

