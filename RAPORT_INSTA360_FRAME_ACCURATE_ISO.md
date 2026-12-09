# Raport weryfikacji przypisania ISO do klatek Insta360 Ace Pro

**Data:** 2026-12-09  
**Projekt:** `C:\_DEV\SportCamComparator`  
**Nagrania:** `F:\Insta\VID_20261204_154427_001.mp4` (`v1.0.80_build1`), `F:\Insta\LRV_20261204_154427_001.lrv` (`v1.0.80_build1`), `F:\Insta\VID_20261208_154158_002.mp4` (`v1.1.0_build1`)  
**Środowisko:** Windows, Python 3.14.7, GPU `AMD Radeon (TM) Graphics` (`0x1002:0x15e7`), `c:\tools\ffmpeg.exe` / `c:\tools\ffprobe.exe`, `D:\SportCamComparator\bin\KomparatorGpuExporter.exe`

---

## 1. Podsumowanie decyzji i wniosek główny

Przeprowadzono pełną weryfikację strumienia `AAAData` (rekord `9`), strumienia `Exposure` (rekord `4`), metadanych `ExtraMetadata` (rekord `1`), tablic kontenera MP4 (`stsz`, `stts`, `ctts`, `elst`) oraz zdekodowanej luminancji klatek wideo (`Y_mean`) dla wszystkich trzech plików w `F:\Insta\`.

**Wniosek jednoznaczny: mimo identycznej liczby rekordów `AAAData` i klatek wideo (`44 201 == 44 201` oraz `45 148 == 45 148`), kolejne rekordy `AAAData` NIE odpowiadają 1:1 kolejnym klatkom wideo w kolejności prezentacji.**

W konsekwencji — zgodnie z wymaganiami zadania (punkty 1–4) — **nie wprowadzono wymuszonego mapowania 1:1 `AAAData[k] -> pts[k]`**, ponieważ pogorszyłoby ono fizyczną zgodność ISO z klatkami wideo (przesunięcie o **31–32 klatki / ~1,04 s**). Zachowano dotychczasową metodę timestampową w [src/telemetry_insta360.py](file:///C:/_DEV/SportCamComparator/src/telemetry_insta360.py) jako bezpieczny fallback, nie zmieniono metody odczytu ekspozycji (`decode_exposure`), zegara ekspozycji ani parserów GoPro i DJI, a w [tests/test_telemetry_insta360.py](file:///C:/_DEV/SportCamComparator/tests/test_telemetry_insta360.py) dodano test regresji spójności podglądu, ASS i D3D11 (`test_bursty_aaa_consistency_preview_ass_d3d11`).

---

## 2. Weryfikacja zgodności 1:1 `AAAData` względem klatek wideo (punkty 1 i 3)

### 2.1. Kontrole formalne (liczba, kompletność, kolejność, brak odrzuceń)

| Parametr | `VID_20261204_154427_001.mp4` | `LRV_20261204_154427_001.lrv` | `VID_20261208_154158_002.mp4` |
| --- | ---: | ---: | ---: |
| Firmware | `v1.0.80_build1` | `v1.0.80_build1` | `v1.1.0_build1` |
| Klatki wideo (`stsz`) | 44 201 | 44 201 | 45 148 |
| `stts` / `ctts` / `elst` | `(44201, 1001)` / `0` / `(44245201, 0)` | `(44201, 1001)` / `0` / `(44245201, 0)` | `(45148, 1001)` / `0` / `(45193148, 0)` |
| Rozmiar `AAAData` (rek. 9) | 2 121 648 B (`rem = 0`) | 2 121 648 B (`rem = 0`) | 2 167 104 B (`rem = 0`) |
| Liczba rekordów `AAAData` | 44 201 | 44 201 | 45 148 |
| `regular_clock_mask` (`keep`) | 44 201 / 44 201 (0 odrzuconych) | 44 201 / 44 201 (0 odrzuconych) | 45 148 / 45 148 (0 odrzuconych) |
| `dt <= 0` / `iso <= 0` | 0 / 0 | 0 / 0 | 0 / 0 |
| Pola `ev`, `exp`, `stat`, `luma_low`, `tmp[0..6]` | Wszystkie `0` | Wszystkie `0` | Wszystkie `0` |

Ponadto rekordy `Exposure` (707 776 B) i `AAAData` (2 121 648 B) w `VID_20261204_154427_001.mp4` oraz `LRV_20261204_154427_001.lrv` są identyczne co do bajtu. W żadnym pliku nie ma przestawienia B-klatek (`ctts` ma przesunięcie `0` dla wszystkich klatek, więc kolejność prezentacji = kolejność dekodowania).

### 2.2. Dowody wykluczające mapowanie 1:1 `AAAData[k] <-> klatka[k]`

Mimo przejścia wszystkich kontroli liczbowych i monotoniczności, trzy niezależne dowody wykazują, że `AAAData[k]` **nie należy** do klatki wideo `k`:

1. **Wspólny zegar z `first_frame_timestamp` i przesunięcie startu o ~1 s (+31–32 klatki w post-roll):**
   - W `VID_20261204_154427_001.mp4`: `first_frame_timestamp = 3 633 920 µs` (`3633,920 ms`), podczas gdy `AAAData[0].t = 4610 ms` (**`+976,080 ms`** po starcie klatki 0). Ostatni rekord `AAAData[44200].t = 1 479 347 ms` wypada w **`1475,7131 s`** od `first_frame_timestamp`, czyli `+0,873 s` *po końcu wideo* (`1474,840 s`), zbieżnie z końcem post-rollu `Exposure` (`1475,7803 s`, różnica `67 ms`).
   - W `VID_20261208_154158_002.mp4`: `first_frame_timestamp = 182 333 201 µs` (`182 333,201 ms`), podczas gdy `AAAData[0].t = 183 394 ms` (**`+1060,799 ms`** po starcie klatki 0). Ostatni rekord `AAAData[45147].t = 1 689 717 ms` wypada w **`1507,3838 s`** od `first_frame_timestamp`, czyli `+0,946 s` *po końcu wideo* (`1506,4383 s`), zbieżnie z końcem post-rollu `Exposure` (`1507,3443 s`, różnica `40 ms`).
   - Dla obu nagrań oba rekordy (`Exposure` i `AAAData`) dzielą ten sam zegar kamery (`dt` między odpowiednikami pozostaje stałe od początku do końca nagrania) i kończą się w tej samej chwili w fazie post-roll, natomiast `AAAData` startuje ~1 s po starcie klatki `0`.

2. **Korelacja 100% skoków migawki (`Exposure`) ze skokami ISO (`AAAData`) na przesunięciu `+31..+32` klatki:**
   - W `VID_20261204_154427_001.mp4`: wszystkie **78 / 78** skoków ISO (`> 0,25 EV`) parują się ze skokami migawki `Exposure[pre_roll + k]` przy przesunięciu `exp_idx - aaa_idx ∈ {31, 32}` (np. pojedyncze impulsy `1/50` w `f=35, 45, 54` odpowiadają skokom ISO w `AAA[3..4]`, `AAA[13]`, `AAA[22]`; blok `f=595..607` odpowiada `AAA[563..575]`), w tym na końcu zakresu skoków (`AAA[14128]` ↔ `f=14159`).
   - W `VID_20261208_154158_002.mp4`: wszystkie **79 / 79** skoków ISO (`> 0,25 EV`) parują się ze skokami migawki przy `exp_idx - aaa_idx ∈ {31, 32}`. W szczególności 28-klatkowy segment `1/100..1/110 s` dla klatek `252..279` (`exp[pre + 252..279]`) odpowiada dokładnie 28-klatkowemu plateau `ISO = 1609` w `AAA[221..248]` (`252 - 221 = 31`, `279 - 248 = 31`), aż do końca zakresu skoków (`AAA[38744]` ↔ `f=38776`).

3. **Bezpośrednia weryfikacja na zdekodowanych klatkach wideo (`ffmpeg`, `Y_mean`):**
   - W `VID_20261208_154158_002.mp4` przejście `1/50 ↔ 1/100` + `ISO ↔ 1609` widoczne jest w średniej luminancji klatek wideo na klatkach **`252`** (`Y_mean: 65,50 → 67,38 → 65,09`) oraz **`280`** (`Y_mean: 55,26 → 56,32 → 53,99`), zgodnie z `Exposure[pre + 252..279]`. Na klatkach `221` i `249` nie występuje żaden skok luminancji (`79,55 → 82,44 → 85,17` oraz `65,70 → 66,34 → 65,21`), co dowodzi, że `AAA[221..248]` nie dotyczy klatek `221..248`.
   - W `VID_20261204_154427_001.mp4` w klatkach `0..24` luminancja rośnie gładko (`36,18..40,70`) mimo skoków `1,5×` w `AAA[3, 13, 22]` (które odpowiadają impulsom migawki `1/50` w klatkach `35, 45, 54`). Z kolei gwałtowne rozjaśnienie sceny w klatkach `358..379` (`Y_mean: 56,11 → 97,24`, przełączenie migawki w `f=379`) odpowiada spadkowi i skokowi ISO w `AAA[326..347]` (`379 - 32 = 347`), podczas gdy `AAA[358..379]` jest już płaskie (`934..948`).

4. **Paczkowanie 3A (~15 Hz w parach po 2 rekordy):**
   - Odstępy czasowe `AAAData` układają się naprzemiennie w pary (`dt = 4..17 ms` wewnątrz pary, `47..72 ms` między parami; mediana `25,5..26 ms`, kwartyle `8 ms` / `59 ms`).
   - Jednoklatkowe impulsy migawki `1/50` na indeksach nieparzystych względem cyklu 3A (`f=611, 629, 641, 643` → `AAA[579, 597, 609, 611]`) są duplikowane na dwa kolejne rekordy (`1362, 1362`; `1420, 1420`; `1437, 1437`; `1443, 1443`), natomiast jednoklatkowe impulsy na indeksach parzystych (`f=608, 614, 624, 632`) nie pojawiają się w `AAAData` wcale.

---

## 3. Pomiary porównawcze przed i po weryfikacji

### 3.1. Zestawienie metod przypisania ISO

Zbadano także wariant kotwiczenia `AAAData` do `first_frame_timestamp` (`t_ff = (raw_t - first_frame_timestamp/1000) / 1000`): w `VID_20261204_154427_001.mp4` utrzymuje on stałe opóźnienie `-77..-110 ms` względem `Exposure` (brak danych ISO dla pierwszych `0,976 s` nagrania) i kompensuje jedynie `11/147` (`7,5%`) skoków migawki, w związku z czym zgodnie z punktem 4 pozostawiono dotychczasową metodę timestampową bez heurystycznych zmian.

| Metoda / metryka | `VID_20261204_154427_001.mp4` | `VID_20261208_154158_002.mp4` |
| --- | --- | --- |
| **Stan przed (dotychczasowa metoda timestampowa)** | | |
| Zgodność EXP (próba co 10. klatkę) | `4419 / 4421` (`99,95%`) | `4510 / 4515` (`99,89%`) |
| Zgodność `get_at(pts[k]).iso == AAAData[k].iso` | `3088 / 4421` (`69,85%`) | `2533 / 4515` (`56,10%`) |
| Kompensacja skoków migawki (`\|ΔEV_exp + ΔEV_iso\| < 0,20`, znak przeciwny) | `7 / 147` (`4,8%`, błąd `0,5736 EV`) | `0 / 85` (`0,0%`, błąd `0,6515 EV`) |
| **Hipotetyczne naiwne mapowanie 1:1 (`AAAData[k] -> pts[k]`, ODRZUCONE)** | | |
| Kompensacja skoków migawki | **`4 / 147` (`2,7%`, błąd `0,6056 EV`)** | **`0 / 85` (`0,0%`, błąd `0,6461 EV`)** |
| **Stan po (zachowany fallback timestampowy + walidacja spójności)** | | |
| Czas odczytu `Insta360Telemetry` (mediana / min..max z 3 prób) | `0,1202 s` (`0,1149..0,1363 s`) | `0,1163 s` (`0,1150..0,1305 s`) |
| Czas odczytu `LRV_20261204_154427_001.lrv` (mediana / min..max) | `0,1183 s` (`0,1151..0,1295 s`) | — |
| Rozbieżności ISO/EXP: Podgląd vs ASS vs D3D11 (wycinek 6s = 179 kl.) | **`0 / 179`** | **`0 / 179`** |
| Rozbieżności ISO/EXP: Podgląd vs D3D11 (pełny klip, co 10. klatkę) | **`0 / 4421`** | **`0 / 4515`** |

---

## 4. Spójność Podgląd / ASS / D3D11 oraz rzeczywisty eksport AMD D3D11 (punkty 5 i 10)

Zweryfikowano, że:
- podgląd (`Insta360Telemetry.get_overlay_text(sec)` → `get_at(sec)`),
- napisy ASS (`GPMFTelemetry.generate_ass` → `get_overlay_text(t)`),
- natywny eksporter D3D11 (`export_prepare.compact_telemetry` → `ExportPipeline::LookupTelemetryText` w [ExportPipeline.cpp](file:///C:/_DEV/SportCamComparator/native/KomparatorGpuExporter/ExportPipeline.cpp))

korzystają z tej samej tablicy próbek `[timestamp, iso, exposure]` oraz identycznego wyszukiwania najbliższego sąsiada z rozstrzyganiem remisów na korzyść wcześniejszej próbki (`<=`), uzyskując **0 rozbieżności** na wszystkich testowanych klatkach.

Wykonano dwa rzeczywiste eksporty sprzętowe **AMD D3D11 Zero-Copy (`AMD_AMF_D3D11`)** za pomocą `D:\SportCamComparator\bin\KomparatorGpuExporter.exe` (przygotowanie konfiguracji przez `export_prepare.prepare_export()` z limitem wycinka `duration_limit_seconds`):

| Para wejściowa | Układ / Audio / Offset / Limit | Wynik `KomparatorGpuExporter.exe` | Strumienie MP4 (`ffprobe`) | Weryfikacja PNG (zgodność z podglądem/ASS) |
| --- | --- | --- | --- | --- |
| `VID_20261204_154427_001.mp4` + `F:\GoPro\2026-12-08\GX010494.MP4` | `left_right`, `both`, `+2,000 s`, `6,0 s` | `hevc_amf`, `180` kl., `21,90 fps`, `8,22 s`; `hwdownload=0`, `hwupload=0`, `software_frames=0`, `exit=0` | Wideo: HEVC `3840×2160` `30000/1001 fps`, `6,006 s`, `side_data=None`; Audio: AAC, `6,016 s` | `0.5s`: lewy `Insta360 Ace Pro` `TIME: 0.501s` `ISO: 1037` `EXP: 1/33`; `4.5s`: `TIME: 4.505s` `ISO: 1218` `EXP: 1/33` (100% zgodne z `get_overlay_text` i `GX010494.MP4` po prawej) |
| `VID_20261208_154158_002.mp4` + `F:\DJI\DJI_20260928071657_0002_D.MP4` | `top_bottom`, `both`, `-1,000 s`, `3,5 s` | `hevc_amf`, `105` kl., `28,33 fps`, `3,71 s`; `hwdownload=0`, `hwupload=0`, `software_frames=0`, `exit=0` | Wideo: HEVC `3840×2160` `30000/1001 fps`, `3,5035 s`, `side_data=None`; Audio: AAC, `3,520 s` | `0.5s`: góra `Insta360 Ace Pro` `TIME: 0.000s` `ISO: 1498` `EXP: 1/33`; `2.5s`: `TIME: 1.503s` `ISO: 1448` `EXP: 1/33` (100% zgodne z `get_overlay_text` i `DJI Osmo Action 6` na dole) |

---

## 5. Testy regresji

Zmiany w repozytorium ograniczono wyłącznie do dodania testu spójności `test_bursty_aaa_consistency_preview_ass_d3d11` w [tests/test_telemetry_insta360.py](file:///C:/_DEV/SportCamComparator/tests/test_telemetry_insta360.py) oraz utworzenia niniejszego raportu:

- `python -m compileall -q src tests` — **PASS**
- `python -m pytest tests -q -rs` — **237 passed, 4 skipped** w `14,64 s`
  - Pominięte 4 testy sprzętowe/binarne (tak jak w `RAPORT_INSTA360_COMPARATOR_FINAL.md`): brak lokalnego `bin\KomparatorGpuExporter.exe` w `C:\_DEV\SportCamComparator` (`tests\test_export_preview.py:88`, `tests\test_universal_export_backends.py:432`), brak GPU Intel (`tests\test_universal_export_backends.py:386`) i NVIDIA (`tests\test_universal_export_backends.py:400`).
