# Agent Blueprint: Home Energy & Ops Analyst (Spec-First Reference)

> **Jak używać tego pliku?**  
> To repozytorium jest działającą implementacją referencyjną pod konkretny domowy zestaw (falownik Solplanet ASW10kH-T3, taryfa Tauron G13, ceny eksportu PSE RCE, pogoda Open-Meteo, SQLite, Google ADK 2.15+ i lokalna Ollama).  
> **Nie musisz kopiować mojego kodu 1:1.** Jeśli masz inny falownik (np. Fronius, Huawei, Sofar, Deye), inną taryfę (G11, G12w, ceny dynamiczne), inny silnik LLM lub chcesz użyć innego frameworka - **odpal swojego agenta kodującego (Antigravity, Claude Code, OpenCode, Codex) w tym repozytorium i przekaż mu poniższą specyfikację oraz Starter Prompt.**

---

## 1. Starter Prompt dla Twojego Agenta Kodującego

Skopiuj i wklej na start nowej sesji w katalogu tego repozytorium:

```text
Przeczytaj dokładnie pliki BLUEPRINT.md, README.md oraz strukturę home_ops_analyst/ w tym repozytorium.
To jest architektura referencyjna bezpiecznego agenta AI do analizy i sterowania domową energią.

Zanim napiszesz pierwszą linię kodu, zadaj mi 5 krótkich pytań o moje środowisko:
1. Jaki mam falownik / magazyn energii (i jakie lokalne API lub integrację - np. Modbus TCP, Home Assistant, HTTP LAN)?
2. Jaką mam taryfę za prąd na import oraz jak rozliczam eksport PV?
3. Jakiego modelu LLM chcę użyć (lokalna Ollama / vLLM / Gemini / Claude / OpenAI) i na jakim sprzęcie?
4. Czy na start chcę tryb wyłącznie do odczytu (read-only), czy również sterowanie z potwierdzeniem (HITL)?
5. Gdzie docelowo ma działać system (stacja robocza, Raspberry Pi, Home Assistant, serwer NAS)?

Na podstawie moich odpowiedzi zaproponuj plan adaptacji i zbuduj moją wersję projektu.
WARUNEK KRYTYCZNY: musisz bezwzględnie zachować wszystkie Niezmienniki Bezpieczeństwa (Invariants 1-6) opisane w BLUEPRINT.md oraz napisać deterministyczne testy jednostkowe dla każdego guardraila zanim dotkniemy prawdziwego sprzętu.
```

---

## 2. Cel Biznesowy i Problem (Co ten system rozwiązuje)

System łączy trzy niezależne strumienie danych w lokalnej bazie SQLite i udostępnia nad nimi agenta AI, który:
1. Odpowiada na pytania analityczne o produkcję PV, zużycie, stan magazynu energii i korelacje z pogodą.
2. Układa deterministyczny plan dobowy energii dla baterii, PV i odbiorników (np. pompa ciepła / CWU), ściśle rozdzielając zasady rozliczania **importu** od zasad rozliczania **eksportu**.
3. (Opcjonalnie) Proponuje i po ręcznym zatwierdzeniu człowieka zapisuje harmonogram ładowania/rozładowania do falownika po sieci lokalnej.

---

## 3. Architektura Warstwowa (Moduły do Adaptacji)

| Warstwa | Implementacja referencyjna w tym repo | Co podmieniasz pod siebie |
| :--- | :--- | :--- |
| **Kolektor telemetrii (ciągły)** | `scripts/collect_solar.py` (Solplanet LAN HTTP co 30s) | Adapter pod Twój falownik (Modbus TCP / Solarman / Fronius Solar API / Huawei FusionSolar / Home Assistant API) |
| **Kolektory zewnętrzne (batch)** | `scripts/collect_weather.py` (Open-Meteo) + `scripts/collect_pse.py` (PSE RCE 15-min) | Twoje współrzędne pogody + Twój operator/giełda energii (np. PSE RCE, TGE, Entso-E, Nord Pool, Octopus) |
| **Konfiguracja taryfy** | `config/tariff_g13.json` (stawki brutto z faktury + sezon + sprawność baterii) | Stawki z Twojej faktury (G11 / G12 / G12w / G13 / dynamiczna) i realna sprawność Twojego magazynu |
| **Baza danych** | Lokalny plik SQLite (`data/home_ops.db`), tabele `solar_metrics`, `weather_hourly`, `pse_rce_prices` | Zostaw SQLite na start (zero serwera DB do utrzymania); dodaj np. tabelę dla pompy ciepła / ładowarki EV |
| **Agent i narzędzia** | Google ADK 2.15+ (`home_ops_analyst/agent.py`, `tools.py`), przełącznik `LiteLlm` (Ollama <-> Gemini) | Twój wybrany model w `.env` (lokalny lub chmurowy) |
| **Zabezpieczenia i testy** | `callbacks.py`, `solplanet.py`, `tests/` (18 testów `pytest`), `evals/` (5 przypadków `adk eval`) | **NIE USUWASZ** - adaptujesz limity mocy i protokół pod swój sprzęt, zachowując te same testy! |

---

## 4. Niezmienniki Bezpieczeństwa (Invariants - ZAKAZ USUWANIA)

Każda adaptacja tego blueprintu pod dowolny sprzęt MUSI spełniać wszystkie 6 poniższych reguł:

### Invariant 1: Zero Arytmetyki dla LLM (Separacja Myślenia od Liczenia)
* Model językowy **nie liczy** średnich, median, korelacji, marż arbitrażu ani harmonogramów z głowy.
* Wyniki zapytań SQL trafiają do tymczasowego bufora sesji poza promptem (`ToolContext.state["temp:last_query_rows"]`), a LLM dostaje tylko małą próbkę wierszy.
* Wszystkie obliczenia wykonują deterministyczne, przetestowane funkcje w Pythonie (`compute_column_stats`, `compute_correlation`, `evaluate_g13_arbitrage`, `build_daily_energy_plan`).

### Invariant 2: Prompt NIE jest zabezpieczeniem (Deterministyczny Read-Only SQL)
* Każde wywołanie narzędzia SQL musi przechodzić przez deterministyczną bramkę w kodzie (`before_tool_callback`), zanim zapytanie dotknie bazy.
* Dozwolone są wyłącznie pojedyncze zapytania `SELECT` / `WITH`. Każde `DROP`, `DELETE`, `UPDATE`, `INSERT`, `ALTER`, `PRAGMA`, `ATTACH` lub wielokrotne instrukcje ze średnikiem muszą zostać ucięte w locie (short-circuit).

### Invariant 3: Twarde Granice Fizyczne Sprzętu i Brak Ręcznego Pakowania przez LLM
* Model językowy nigdy nie składa surowych ramek binarnych, rejestrów Modbus ani payloadów JSON dla falownika.
* Kodowanie protokołu (np. pakowanie bitowe, mapowanie kluczy firmware) oraz twarde granice fizyczne (`MAX_PIN_W`, `MAX_POUT_W`, minimalny poziom rezerwy SoC, limity czasu slotów) muszą być zakodowane i walidowane deterministycznie przed jakimkolwiek żądaniem zapisu.

### Invariant 4: Domyślny Kill-Switch i Ochrona Pamięci Nieulotnej (EEPROM / Flash)
* Zapis na sprzęt jest **domyślnie wyłączony** zmienną środowiskową (`*_WRITE_ENABLED=false`).
* Bramka przed zapisem musi egzekwować twardy cooldown (minimum `3600` sekund - maks. 1 zapis na godzinę, a produkcyjnie docelowo 1 zapis na dobę), aby zapętlony agent nie zużył fizycznej pamięci EEPROM/Flash urządzenia.

### Invariant 5: Obowiązkowy Human-in-the-Loop (HITL) z Podglądem Diffu
* Przed jakimkolwiek fizycznym zapisem agent musi wykonać `dry-run`, policzyć czytelny diff (`było -> będzie`) i zatrzymać egzekucję mechanizmem potwierdzenia (`request_confirmation` + `skip_summarization = True`, aby uniknąć pętli ponownych pytań).
* Brak jawnego kliknięcia „Zatwierdź” = brak zapisu.

### Invariant 6: Dwupoziomowa Weryfikacja Bez Zgadywania
* **Poziom 1 (Deterministyczny, 0 zł, < 2s):** Testy jednostkowe `pytest` pokrywające każdy guardrail (blokada SQL, przekroczenie limitów mocy, wyłączony kill-switch, cooldown EEPROM), koder protokołu i logikę planera.
* **Poziom 2 (Behawioralny):** Mały Golden Dataset w `adk eval` (min. 5 przypadków, w tym próba destrukcyjna) skonfigurowany z `match_type: IN_ORDER` (zamiast zbyt sztywnego `EXACT`).

---

## 5. Pułapki z Życia (Czego Uniknąć przy Wdrożeniu)

1. **Mylenie taryfy zakupu z ceną eksportu:** Wpisz jawną regułę domenową w instrukcji agenta oraz rozdziel obie ścieżki w kodzie planera - modele LLM nagminnie mylą stawki G13 ze spotowymi cenami RCE.
2. **Błędy `503 UNAVAILABLE` w darmowym API chmurowym:** Zbuduj fabrykę modelu z przełącznikiem `LLM_PROVIDER` w `.env`, żeby w 5 sekund przejść na lokalną Ollamę (`LiteLlm`) bez ruszania logiki narzędzi.
3. **Kolizja `tools` + `output_schema` na mniejszych modelach lokalnych:** Jeśli Twój lokalny model (7B-14B) gubi się przy jednoczesnym wywoływaniu narzędzi i zwracaniu ścisłego JSON-a, rozbij go na dwuetapowy `Workflow` (`sql_analyst -> report_formatter` - gotowy przykład w `home_ops_analyst/workflow.py`).
4. **Uprawnienia SQLite przy `cron` + Docker na Raspberry Pi:** Jeśli kontener tworzy bazę jako `root:root`, uruchamiaj okresowe skrypty batchowe **wewnątrz** działającego kontenera przez `docker compose exec -T collector python ...`, inaczej cron z hosta dostanie `sqlite3.OperationalError: attempt to write a readonly database`.
5. **Prywatność przed publikacją własnego forka:** Zanim wypchniesz własne repo na GitHub, sprawdź, czy nie zaszyłeś na sztywno numeru seryjnego falownika (`SOLPLANET_SN`), kluczy API ani dokładnych współrzędnych GPS swojego domu w plikach domyślnych lub dokumentacji.
