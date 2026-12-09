# Raport końcowej walidacji Insta360 Ace Pro w SportCamComparator

**Data:** 2026-12-09  
**Projekt:** `C:\_DEV\SportCamComparator`  
**Środowisko:** Windows, Python 3.14.7, GPU `AMD Radeon (TM) Graphics` (sterownik `31.0.21925.1001`, `0x1002:0x15e7`), `c:\tools\ffmpeg.exe` / `c:\tools\ffprobe.exe`, natywny eksporter `D:\SportCamComparator\bin\KomparatorGpuExporter.exe` (zgodny źródłowo 1:1 z `native/KomparatorGpuExporter/`).

Nie wprowadzono żadnych zmian funkcjonalnych w kodzie parserów ani potoku eksportu.

---

## 1. Synchronizacja timestampów ISO i ekspozycji względem rzeczywistych PTS wideo

Przeanalizowano nagranie `F:\Insta\VID_20261204_154427_001.mp4` (`3840×2160` HEVC, `19,41 GB`) przez bezpośredni odczyt tablic kontenera MP4 (`stts`, `ctts`, `elst`), weryfikację `ffprobe` oraz dekodowanie surowych rekordów trailera (`src/telemetry_insta360.py`).

### Parametry strumienia wideo
- `stts`: `[(44201, 1001)]` przy `timescale = 30000` (stały klatkaż `30000/1001 ≈ 29,970030 fps`, okres klatki `33,366667 ms`).
- Liczba klatek wideo: **44 201**.
- Pierwszy PTS: `0.000000 s`; ostatni PTS (klatka `44200`): `1474.806667 s`; czas końca ostatniej klatki: `1474.840033 s` (`1474,840 s`).
- `ffprobe` potwierdził identyczne znaczniki PTS (`0.000000`, `0.033367`, `0.066733`, …).

### Porównanie strumienia ISO (rekord 9 `AAAData`) względem PTS wideo
- Liczba próbek: **44 201** (dokładnie 1:1 z liczbą klatek wideo), zakres `0.000000..1474.737000 s`.
- Odstępy między próbkami: średnio `33,365090 ms`, z naprzemiennym jitterem paczkowania 3A (`dt_min = 4,0 ms`, `dt_max = 69,0 ms`).
- Różnica `t_iso[k] - pts[k]`:
  - klatka `0` (`0.000 s`): `0,000 ms`
  - klatka `1000` (`33.367 s`): `-26,667 ms`
  - klatka `10000` (`333.667 s`): `-32,667 ms`
  - klatka `22100` (`737.403 s`): `-48,333 ms`
  - klatka `33000` (`1101.100 s`): `-58,000 ms`
  - klatka `44200` (`1474.807 s`): `-69,667 ms`
- Regresja liniowa względem PTS: nachylenie **`-31,336 ppm`** (`-46,21 ms` narastająco w całym klipie), wyraz wolny `-11,179 ms`.

### Porównanie strumienia ekspozycji (rekord 4 `Exposure`) względem PTS wideo
- Liczba próbek: **44 236**, zakres `-0.148100..1475.780322 s`.
- Zegar sensora bardzo równomierny: `dt_mean = 33,365625 ms` (`dt_min = 33,343 ms`, `dt_max = 33,387 ms`).
- Struktura próbek względem 44 201 klatek wideo:
  - `exp[0..4]` (`-0.148100 s` do `-0.014639 s`): **5 próbek pre-roll** przed klatką `0`.
  - `exp[5..44205]` (`+0.018728 s` do `1474.779353 s`): **44 201 próbek** odpowiadających 1:1 klatkom wideo.
  - `exp[44206..44235]` (`1474.812721 s` do `1475.780322 s`): **30 próbek post-roll** po ostatniej klatce wideo.
- Różnica `t_exp[5 + k] - pts[k]`:
  - klatka `0` (`0.000 s`): `+18,728 ms` (poprzednia próbka `exp[4]` leży w `-14,639 ms`)
  - klatka `1000` (`33.367 s`): `+17,686 ms`
  - klatka `10000` (`333.667 s`): `+8,310 ms`
  - klatka `22100` (`737.403 s`): `-4,290 ms`
  - klatka `33000` (`1101.100 s`): `-15,648 ms`
  - klatka `44200` (`1474.807 s`): `-27,314 ms`
- Regresja liniowa względem PTS: nachylenie **`-31,219 ppm`** (`-46,04 ms` narastająco w całym klipie).

### Zgodność wartości odczytanych przez `Insta360Telemetry.get_at(pts[k])`
Na próbie **4421 klatek** (co 10. klatka z całego nagrania 24,5 min):
- **EXP:** zgodność mianownika `1/N` w **`4419 / 4421` (99,95%)** klatek.
- **ISO:** średnia różnica bezwzględna **`2,482`**, dokładna zgodność w **`3088 / 4421` (69,85%)**; sporadyczne przesunięcie o 1 klatkę na granicach przełączenia migawki `1/50 ↔ 1/33` (skok ISO o `1,5×`) wynika z jittera 3A (~30 ms) oraz różnicy kwarcu `-31,2 ppm` (`< 1,4` klatki pod koniec 24,5-minutowego filmu).

---

## 2. Wyjaśnienie różnicy `1474,840 s` vs `1475,780 s` (post-roll vs dryft zegara)

**Wniosek jednoznaczny: różnica `+0,940 s` (`1475,780 s` względem czasu filmu `1474,840 s`) jest wywołana przez post-roll sensora, a nie przez dodatni dryft zegara.**

Dowody z pomiarów:
1. **Znak rzeczywistego dryftu zegara jest przeciwny (ujemny):** oba niezależne zegary kamery (`Exposure` oraz `AAAData`) biegną względem nominalnego `30000/1001` kontenera MP4 z identyczną odchyłką **`-31,2 ppm`** (`33,3656 ms` zamiast `33,3667 ms` na klatkę). W efekcie próbka odpowiadająca ostatniej klatce wideo (`44200`, PTS `1474,807 s`) ma timestamp ekspozycji **`1474,779 s`** (`-27,3 ms` *przed* PTS) oraz ISO **`1474,737 s`** (`-69,7 ms` *przed* PTS).
2. **Dodatkowe 30 próbek po końcu wideo:** bezpośrednio po `exp[44205] = 1474.779353 s` rekord `Exposure` zawiera jeszcze **30 kolejnych próbek** (`exp[44206..44235]`) od `1474.812721 s` do `1475.780322 s` (wszystkie z migawką `1/33 s`), w regularnym kroku `33,366 ms`. Stanowią one symetryczny odpowiednik **5 próbek pre-roll** przed startem nagrania (`5 + 44 201 + 30 = 44 236`).
3. **Brak automatycznego skalowania timestampów jest prawidłowy:** przeskalowanie osi czasu o współczynnik `1474,840 / 1475,780` wprowadziłoby sztuczny błąd **`-0,940 s` (~28 klatek)** na końcu filmu. Bez skalowania błąd zegara na całym 24,5-minutowym nagraniu nie przekracza `~46 ms` (~1,4 klatki).

---

## 3. Poprawność nakładek po ręcznym przesunięciu synchronizacji

Zweryfikowano pełną ścieżkę w rzeczywistym oknie `MainWindow` (`PreviewSync`, `_recalc_offset_from_positions`, `_step_frame`, `_tick`, `update_overlays`):

1. **Insta360 + GoPro** (`F:\Insta\VID_20261204_154427_001.mp4` + `F:\GoPro\2026-12-07\GX010492.MP4`):
   - **Dodatni offset ręczny (`+7000 ms`, P1=12000 ms, P2=5000 ms):** dla pozycji osi wspólnej `0 / 5000 / 12000 / 20000 ms` nakładki raportowały dokładnie `P1=0/5/12/20 s` (`Insta360 Ace Pro`) i `P2=0/0/5/13 s` (`MISSION 1`), w tym poprawne zatrzymanie na `TIME : 0.000s` w fazie `delay2`.
   - **Ujemny offset ręczny (`-6000 ms`, P1=4000 ms, P2=10000 ms):** dla `3000 / 10000 / 15000 ms` nakładki pokazywały `P1=0/4/9 s` i `P2=3/10/15 s`, z pełną zgodnością tekstów `get_overlay_text()`.
   - **Krok pojedynczej klatki (`_step_frame(1, +1)`):** offset zmienił się z `-6000 ms` na `-5967 ms`, a nakładka P1 odświeżyła się na `TIME : 9.033s`.
2. **Insta360 + DJI** (`F:\Insta\VID_20261204_154427_001.mp4` + `F:\DJI\DJI_20260928071657_0002_D.MP4`, długość DJI `2496 ms`):
   - **Dodatni offset ręczny (`+4000 ms`, P1=5000 ms, P2=1000 ms):** przy `t = 0 / 2000 / 4000 / 5000 / 6000 ms` uzyskano `P1=0/2/4/5/6 s` i `P2=0/0/0/1/2 s`.
   - **Ujemny offset ręczny (`-1500 ms`, P1=500 ms, P2=2000 ms):** przy `t = 500 / 1500 / 2000 / 3500 ms` uzyskano `P1=0/0/0.5/2.0 s` i `P2=0.5/1.5/2.0/2.496 s` (poprawne przytrzymanie końca krótszego klipu DJI).

---

## 4. Rzeczywisty eksport AMD D3D11 Zero-Copy (`AMD_AMF_D3D11`)

Ponieważ w katalogu źródłowym `C:\_DEV\SportCamComparator` nie ma zbudowanego podkatalogu `bin\`, eksport wykonano przez `export_prepare.prepare_export()` (z wygenerowaniem rzeczywistego `gpu_export_config.json`) oraz uruchomienie natywnego `D:\SportCamComparator\bin\KomparatorGpuExporter.exe` (kod C++17 w `native/KomparatorGpuExporter/` zweryfikowany jako identyczny 1:1 z `D:\SportCamComparator\native\KomparatorGpuExporter/`, `--probe --encoder amf` → `hevc_amf`, `0x1002:0x15e7`). Dla obu par użyto rzeczywistych plików z niezerowym ręcznym offsetem i limitem testowego wycinka `duration_limit_seconds`.

| Test | Układ / Audio / Offset | Wynik D3D11 Zero-Copy | Strumienie MP4 (`ffprobe` + `volumedetect`) | Kontrola wizualna PNG |
| --- | --- | --- | --- | --- |
| **Insta360 + GoPro** (`VID_20261204_154427_001.mp4` + `GX010494.MP4`) | `left_right`, `audio=both`, `offset=+2.000 s`, limit `6.0 s` | `AMD_AMF_D3D11` (`hevc_amf`), `180` kl., `16.06 fps`, czas `12.34 s`; `hwdownload=0`, `hwupload=0`, `software_frames=0` | Wideo: HEVC `3840×2160` `yuv420p` `30000/1001 fps`, `6.006 s`, `side_data=None` (`rot=180` znormalizowana); Audio: AAC `48 kHz` stereo, `6.016 s`, `mean=-32.2 dB`, `max=-14.8 dB` | Klatki `0.5s` i `4.5s`: oba obrazy proste, prawidłowy padding, brak artefaktów; lewy `Insta360 Ace Pro` `2026-12-04 15:44:27` `TIME: 0.501s` `ISO: 1037` `EXP: 1/33` → `15:44:31` `TIME: 4.505s` `ISO: 1218` `EXP: 1/33`; prawy `MISSION 1` `2026-12-08 06:36:08` `TIME: 0.000s` `ISO: 3408` `EXP: 1/111` → `06:36:10` `TIME: 2.505s` `ISO: 8118` `EXP: 1/53` |
| **Insta360 + DJI** (`VID_20261204_154427_001.mp4` + `DJI_20260928071657_0002_D.MP4`) | `top_bottom`, `audio=both`, `offset=-1.000 s`, limit `3.5 s` | `AMD_AMF_D3D11` (`hevc_amf`), `105` kl., `19.72 fps`, czas `6.30 s`; `hwdownload=0`, `hwupload=0`, `software_frames=0` | Wideo: HEVC `3840×2160` `yuv420p` `30000/1001 fps`, `3.5035 s`, `side_data=None` (`rot=180` znormalizowana); Audio: AAC `48 kHz` stereo, `3.520 s`, `mean=-38.5 dB`, `max=-9.3 dB` | Klatki `0.5s` i `2.5s`: oba obrazy proste, prawidłowy padding; góra `Insta360 Ace Pro` `2026-12-04 15:44:27` `TIME: 0.000s` `ISO: 981` `EXP: 1/50` → `15:44:28` `TIME: 1.503s` `ISO: 1117` `EXP: 1/33`; dół `DJI Osmo Action 6` `2026-09-28 07:16:57` `TIME: 0.501s` `ISO: 6400` `EXP: 1/160` → `07:16:59` `TIME: 2.469s` `ISO: 5420` `EXP: 1/200` |

*(Uwaga: w trakcie sesji katalog `F:\GoPro\2026-12-07\` przestał być dostępny po pierwszej części testów, więc do eksportu D3D11 użyto równorzędnego nagrania `F:\GoPro\2026-12-08\GX010494.MP4` z tej samej kamery `MISSION 1` i z tą samą rotacją `-180°`.)*

---

## 5. Przyczyna czasu odczytu telemetrii GoPro `3,2175 s` z pliku `0,93 GB`

Pomiar etapów `MP4Metadata` / `GPMFTelemetry` na pliku `F:\GoPro\2026-12-07\GX010492.MP4` (`0,93 GB`, `156` paczek `gpmd`, łącznie `3 518 520 B` = `3,36 MiB`, średnio `22,55 KB`/paczkę) oraz porównanie między woluminami:

| Plik / nośnik | Rozmiar | Paczki `gpmd` | `MP4Metadata` | `sample_table` | `read_track_payload` | `parse_gpmf` | Cały `create_telemetry` (ciepły cache) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `F:\GoPro\2026-12-07\GX010492.MP4` (USB `F:`) | `0,93 GB` | 156 (`3,52 MB`) | `0,1191 s` | `0,0002 s` | **`7,9341 s`** (zimny cache; poprzednio `3,2175 s`) | `0,0925 s` | **`0,1645 s`** |
| `F:\GoPro\2026-12-08\GX010494.MP4` (USB `F:`) | `8,99 GB` | 1571 (`34,50 MB`) | `0,1310 s` | `0,0021 s` | **`38,7742 s`** (zimny cache) | `1,0112 s` | `7,4517 s` |
| `D:\GoPro\GX010370.MP4` (wewnętrzny `D:`) | `1,20 GB` | 183 (`4,10 MB`) | `0,0017 s` | `0,0003 s` | **`0,1104 s`** | `0,1445 s` | `0,2344 s` |

### Zidentyfikowana przyczyna
1. **Główny czynnik (~95%+ czasu przy zimnym buforze OS):** w `src/telemetry_mp4.py` metoda `MP4Metadata.read_track_payload()` wykonuje dla każdej próbki `gpmd` osobne `file.seek(offset)` + `file.read(size)` w pętli (z domyślnym buforem 8 KB Pythona). W plikach GoPro `gpmd` jest przeplatany wewnątrz `mdat` co ~1 s (~6 MB materiału wideo między paczkami). Na zewnętrznym dysku USB `F:` (`JMicron Tech`, 1 TB USB) **156 rozproszonych skoków głowicy / komend USB** przy zimnym cache kosztuje ~`20–50 ms` na paczkę (`156 × ~20,6 ms ≈ 3,2 s`). Po załadowaniu tych stron do bufora systemu Windows ten sam odczyt spada do `0,1645 s`, a na dysku wewnętrznym `D:` (`1,20 GB`, `183` paczek) trwa tylko `0,1104 s`.
2. **Drobne narzuty poboczne (~0,25 s łącznie):**
   - `telemetry_factory.py` buduje `MP4Metadata(filename)` dwukrotnie (raz do wykrycia ścieżki `gpmd`, drugi raz w `extract_gpmf()`).
   - Przy braku `GPSU` `GPMFTelemetry._extract_time_base()` uruchamia zewnętrzny proces `ffprobe` (`_get_creation_time`: `0,0405 s`), mimo że `MP4Metadata` ma już `mvhd.created`.
   - `parse_gpmf()` dekoduje w Pythonie wszystkie 51 500 wpisów TLV (łącznie z nieużywanymi czujnikami IMU/GPS).
3. **Dlaczego Insta360 jest ~30× szybsza na tym samym dysku USB `F:` (`0,113 s`):** rekordy `Metadata`, `Exposure` i `AAAData` leżą jako ciągłe bloki w trailerze na końcu pliku, więc wymagają zaledwie kilku sekwencyjnych odczytów zamiast setek rozproszonych `seek()` po `mdat`.

Zgodnie z zaleceniem nie wprowadzono żadnych zmian w parserze GoPro.

---

## 6. Testy regresji

Uruchomione z katalogu głównego `C:\_DEV\SportCamComparator`:
- `python -m compileall -q src tests` — **PASS**
- `python -m pytest tests -q` — **236 passed, 4 skipped** w `17,11 s`
  - Powody pominięcia 4 testów (`-rs`):
    - `tests\test_export_preview.py:88` — brak lokalnego `bin\KomparatorGpuExporter.exe` w `C:\_DEV\SportCamComparator`
    - `tests\test_universal_export_backends.py:386` — brak GPU Intel na stanowisku
    - `tests\test_universal_export_backends.py:400` — brak GPU NVIDIA na stanowisku
    - `tests\test_universal_export_backends.py:432` — brak lokalnego `bin\KomparatorGpuExporter.exe` w `C:\_DEV\SportCamComparator`
