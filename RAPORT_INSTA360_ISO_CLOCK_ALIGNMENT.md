# Raport wyrównania zegara ISO (`AAAData`) Insta360 Ace Pro

**Data:** 2026-12-09  
**Projekt:** `C:\_DEV\SportCamComparator`  
**Nagrania:** `F:\Insta\VID_20261204_154427_001.mp4` (`v1.0.80_build1`), `F:\Insta\LRV_20261204_154427_001.lrv` (`v1.0.80_build1`), `F:\Insta\VID_20261208_154158_002.mp4` (`v1.1.0_build1`)  
**Środowisko:** Windows, Python 3.14.7, GPU `AMD Radeon (TM) Graphics` (`0x1002:0x15e7`), `c:\tools\ffmpeg.exe` / `c:\tools\ffprobe.exe`, `D:\SportCamComparator\bin\KomparatorGpuExporter.exe`

---

## 1. Podsumowanie wdrożenia

Zbadano cztery warianty synchronizacji osi czasu rekordów `AAAData` (ISO) względem `first_frame_timestamp` i zegara `Exposure` na obu wersjach firmware (`v1.0.80_build1` i `v1.1.0_build1`).

Na podstawie pomiarów wdrożono w [src/telemetry_insta360.py](file:///C:/_DEV/SportCamComparator/src/telemetry_insta360.py) wariant 4 (`_align_iso_timestamps` + brak ekstrapolacji wstecz w `_build_samples`):
1. **Brak stałych magicznych (`1000 ms` / `31–32` klatki):** gdy `AAAData` dzieli wspólny zegar z `first_frame_timestamp` i pokrywa się czasowo z `Exposure`, oś czasu jest kotwiczona do `first_frame_timestamp` z `ExtraMetadata`.
2. **Automatyczna korekta resztkowa dopasowana do paczkowania 3A (~15 Hz):** pary rekordów `AAAData` (`dt < 25 ms`) są redukowane do cyklu 3A (~`66,7 ms`), a przeciwstawne skoki `Exposure` i ISO (`|Δlog2| > 0,25 EV`) są korelowane rzadką funkcją jądrową (`±40 ms`). Na `v1.0.80_build1` wykrywa to dynamicznie przesunięcie resztkowe **`+104 ms`**, a na `v1.1.0_build1` (już zsynchronizowanym w granicach pół klatki) pozostawia **`0 ms`**.
3. **Brak fikcyjnych danych na początku filmu:** klatki przed startem `AAAData` (pierwsze `32` klatki, `< 1,0677 s`) mają `iso = None` zamiast ekstrapolacji z `AAAData[0]`.
4. **Bez zmian poza `AAAData`:** nie zmieniono `decode_exposure`, parserów GoPro i DJI ani kodu GPU C++. Nie jest deklarowana dokładność jednoklatkowa ISO, ponieważ kamera rejestruje 3A z częstotliwością ~15 Hz (aktualizacja co ~2 klatki) i pomija część 1-klatkowych impulsów migawki na parzystych klatkach cyklu.

---

## 2. Porównanie 4 wariantów na obu wersjach firmware

### 2.1. Zależność zegarów w surowych rekordach

| Parametr | `VID_20261204_154427_001.mp4` (`v1.0.80_build1`) | `VID_20261208_154158_002.mp4` (`v1.1.0_build1`) |
| --- | ---: | ---: |
| `first_frame_timestamp` | `3633,920 ms` | `182 333,201 ms` |
| `AAAData[0].t - first_frame_ms` | `+976,080 ms` | `+1060,799 ms` |
| Próbki w parach (`dt < 25 ms`) | `22 100 / 44 200` (`50,00%`) | `22 573 / 45 147` (`50,00%`) |
| Zmiany ISO wewnątrz pary (`dt < 25 ms`) | `18 / 22 100` (`0,08%`) | `12 / 22 573` (`0,05%`) |
| Różnica `t_exp - t_ff` na skokach (`początek → koniec`) | `+109..+110 ms` (stała w czasie) | `-7,9..-5,5 ms` (stała w czasie) |

### 2.2. Zgodność kompensacji skoków `Exposure` i `ISO` z tolerancją `±0`, `±1`, `±2`, `±4` klatki

Metryka mierzy odsetek skoków migawki (`|Δlog2(exp)| > 0,25`, `147` w `VID_20261204_154427_001.mp4` i `85` w `VID_20261208_154158_002.mp4`), dla których w oknie `±tol` klatek występuje kompensujący skok ISO o przeciwnym znaku (`|Δlog2(exp) + Δlog2(iso)| < 0,25`):

#### `VID_20261204_154427_001.mp4` / `LRV_20261204_154427_001.lrv` (`v1.0.80_build1`, `147` skoków migawki, `78` skoków ISO w `AAAData`)

| Wariant | `±0` klatek | `±1` klatka | `±2` klatki | `±4` klatki | Uwagi |
| --- | ---: | ---: | ---: | ---: | --- |
| 1. Obecny parser (`t_rel` od `AAA[0]`) | `7` (`4,8%`) | `18` (`12,2%`) | `27` (`18,4%`) | `44` (`29,9%`) | Błąd ~`-1,08 s`, fałszywe ISO na starcie |
| 2. Bezpośrednie kotwiczenie `first_frame_timestamp` | `9` (`6,1%`) | `25` (`17,0%`) | `39` (`26,5%`) | `117` (`79,6%`) | Pozostaje opóźnienie resztkowe `~-100 ms` |
| 3. Kotwiczenie + mediana różnic bez grupowania 3A (`+75,6 ms`) | `39` (`26,5%`) | `76` (`51,7%`) | `87` (`59,2%`) | `114` (`77,6%`) | Wrażliwe na asymetrię krótkich oscylacji |
| **4. Dopasowanie 15 Hz `AAAData` do `Exposure` (`+104,0 ms`, wdrożone)** | **`37` (`25,2%`)** | **`76` (`51,7%`)** | **`85` (`57,8%`)** | **`112` (`76,2%`)** | **~97% wszystkich 78 skoków ISO w `AAAData` w `±1` kl.; `32` kl. startowe = `None`** |

#### `VID_20261208_154158_002.mp4` (`v1.1.0_build1`, `85` skoków migawki, `79` skoków ISO w `AAAData`)

| Wariant | `±0` klatek | `±1` klatka | `±2` klatki | `±4` klatki | Uwagi |
| --- | ---: | ---: | ---: | ---: | --- |
| 1. Obecny parser (`t_rel` od `AAA[0]`) | `0` (`0,0%`) | `1` (`1,2%`) | `1` (`1,2%`) | `3` (`3,5%`) | Błąd ~`-1,06 s`, fałszywe ISO na starcie |
| 2. Bezpośrednie kotwiczenie `first_frame_timestamp` | `34` (`40,0%`) | `73` (`85,9%`) | `80` (`94,1%`) | `84` (`98,8%`) | Szczyt `xcorr` `+20 ms` (`+0,8%` vs `0 ms`), brak korekty zbędnej |
| 3. Kotwiczenie + mediana różnic bez grupowania 3A (`+25,7 ms`) | `36` (`42,4%`) | `76` (`89,4%`) | `81` (`95,3%`) | `83` (`97,6%`) | Podobna jakość do wariantu 2/4 |
| **4. Dopasowanie 15 Hz `AAAData` do `Exposure` (`0,0 ms`, wdrożone)** | **`34` (`40,0%`)** | **`73` (`85,9%`)** | **`80` (`94,1%`)** | **`84` (`98,8%`)** | **Tryb `first_frame_timestamp`, `32` kl. startowe = `None`** |

### 2.3. Walidacja offline na luminancji zdekodowanych klatek (`ffmpeg`, `Y_mean`)

Dla `VID_20261204_154427_001.mp4` (klatki `35..649`) liczba pozornych skoków całkowitego EV (`|Δlog2(exp · iso)| > 0,35 EV` przy gładkiej luminancji obrazu `|Δlog2(Y_mean)| < 0,15 EV`) spadła z **`34`** (obecny parser, `rms_dEV = 0,1438`) i **`35`** (samo `t_ff`, `rms_dEV = 0,1396`) do **`24`** w wariancie 4 (`rms_dEV = 0,1171`, redukcja artefaktów o `29,4%`). W `VID_20261208_154158_002.mp4` (klatki `190..294`) `rms_dEV` spadło z `0,2193` do `0,2127` (pozostałe `6` skoków to jednoklatkowe przesunięcia `±1` kl. wynikające z cyklu 3A ~15 Hz na granicach klatek `232`, `252`, `280`).

---

## 3. Zachowanie zegara Exposure i wydajności odczytu

- **Zgodność `Exposure` (co 10. klatkę):** `4418 / 4421` (**`99,93%`**) w `VID_20261204_154427_001.mp4` i `LRV_20261204_154427_001.lrv`; `4511 / 4515` (**`99,91%`**) w `VID_20261208_154158_002.mp4` (bez zmian w `decode_exposure`).
- **Wydajność `create_telemetry` (mediana / min z 3 pomiarów na `F:\Insta\`):**
  - `VID_20261204_154427_001.mp4`: mediana `0,1429 s` (`min = 0,1236 s`, `provider_seconds = 0,1179 s`);
  - `LRV_20261204_154427_001.lrv`: mediana `0,1261 s` (`min = 0,1209 s`, `provider_seconds = 0,1178 s`);
  - `VID_20261208_154158_002.mp4`: mediana `0,1258 s` (`min = 0,1254 s`, `provider_seconds = 0,1189 s`).
  Rzadka korelacja 15 Hz nie wprowadza analizy wideo i wykonuje się w `~1,5–2,5 ms`.

---

## 4. Spójność Podgląd / ASS / D3D11 oraz eksport AMD D3D11

1. **Brakujące ISO na początku nagrania (`t < ~1,068 s`, klatki `0..31`):**
   - W `TelemetrySample` pole `iso = None` (brak generowania fikcyjnych wartości).
   - **Podgląd i ASS (`get_overlay_text`):** pomijają linię `ISO  :`, zachowując poprawną linię `EXP` (np. `TIME : 0.500s | EXP : 1/33`).
   - **D3D11 (`compact_telemetry` → [ExportPipeline.cpp](file:///C:/_DEV/SportCamComparator/native/KomparatorGpuExporter/ExportPipeline.cpp)):** JSON przenosi `null` (`sample.iso = -1` w `Config.cpp`), a niemodyfikowany kod GPU wyświetla jawnie `ISO  : None`.
2. **Spójność danych we wszystkich ścieżkach:**
   - Test krzyżowy `Preview == ASS == D3D11 compact_telemetry`: **`0` rozbieżności** na `179` klatkach dla wszystkich trzech nagrań Insta360.
3. **Rzeczywisty eksport `AMD_AMF_D3D11` (`D:\SportCamComparator\bin\KomparatorGpuExporter.exe`):**
   - `VID_20261204_154427_001.mp4` + `F:\GoPro\2026-12-08\GX010494.MP4` (`left_right`, `audio=both`, `offset=+2,0 s`, `limit=6,0 s`): `hevc_amf`, `180` kl., `20,61 fps`, `8,73 s`, `hwdownload=0`, `hwupload=0`, `software_frames=0`, `exit=0`. Klatki PNG: `0.5s` (`Insta360 Ace Pro | TIME: 0.501s | ISO: None | EXP: 1/33`), `4.5s` (`TIME: 4.505s | ISO: 1195 | EXP: 1/33`).
   - `VID_20261208_154158_002.mp4` + `F:\DJI\DJI_20260928071657_0002_D.MP4` (`top_bottom`, `audio=both`, `offset=-1,0 s`, `limit=3,5 s`): `hevc_amf`, `105` kl., `20,93 fps`, `5,02 s`, `hwdownload=0`, `hwupload=0`, `software_frames=0`, `exit=0`. Klatki PNG: `0.5s` (`Insta360 Ace Pro | TIME: 0.000s | ISO: None | EXP: 1/33`), `2.5s` (`TIME: 1.503s | ISO: 1476 | EXP: 1/33`).

---

## 5. Zmiany w kodzie i testy regresji

- Zmieniono wyłącznie:
  - [src/telemetry_insta360.py](file:///C:/_DEV/SportCamComparator/src/telemetry_insta360.py) — dodano `_align_iso_timestamps()`, rozszerzono `decode_iso()` o opcjonalne wyrównanie do `first_frame_timestamp` + korelację 15 Hz z `Exposure` (z pełnym fallbackiem dla osobnych zegarów) oraz oznaczono brakujące próbki przed startem `AAAData` jako `None` w `_build_samples()`.
  - [tests/test_telemetry_insta360.py](file:///C:/_DEV/SportCamComparator/tests/test_telemetry_insta360.py) — dodano `test_same_clock_anchoring_and_unavailable_start_iso` oraz `test_15hz_burst_xcorr_residual_offset_correction`.
- Testy regresji po końcowej edycji:
  - `python -m compileall -q src tests` — **PASS**
  - `python -m pytest tests -q -rs` — **239 passed, 4 skipped** w `13,57 s` (4 pominięcia wynikają wyłącznie z braku lokalnego `bin\KomparatorGpuExporter.exe` w `C:\_DEV\SportCamComparator` oraz braku GPU Intel i NVIDIA na stanowisku).
