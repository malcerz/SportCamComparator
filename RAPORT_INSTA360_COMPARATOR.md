# Raport wdrożenia obsługi Insta360 Ace Pro w SportCamComparator

**Data:** 2026-12-08  
**Projekt:** `C:\_DEV\SportCamComparator`  
**Środowisko:** Windows, Python 3.14.7, AMD Radeon (TM) Graphics (`31.0.21925.1001`), FFmpeg `c:\tools\ffmpeg.EXE` / `c:\tools\ffprobe.EXE`

---

## 1. Zmienione i dodane pliki

- [src/telemetry_insta360.py](file:///C:/_DEV/SportCamComparator/src/telemetry_insta360.py) — nowy natywny moduł odczytu binarnego trailera Insta360 oraz provider `Insta360Telemetry`.
- [src/telemetry_factory.py](file:///C:/_DEV/SportCamComparator/src/telemetry_factory.py) — detekcja trailera Insta360 przez `has_insta360_trailer()` przed uruchomieniem `MP4Metadata`, z bezpiecznym fallbackiem do `NullTelemetry` przy uszkodzonym trailerze (z zachowaniem wyjątku `TelemetryError` dla anulowania).
- [tests/test_telemetry_insta360.py](file:///C:/_DEV/SportCamComparator/tests/test_telemetry_insta360.py) — testy syntetyczne i integracyjne (11 testów: detekcja po treści, odczyt przez `seek`, rozdzielne zegary ISO/ekspozycji, data/czas lokalny i DST bez podwójnego przesunięcia, nakładka i ASS, uszkodzone trailery, brakujące/uszkodzone rekordy, błędne timestampy, anulowanie, `prepare_export` dla D3D11 / NVIDIA Modern / Legacy / CPU).
- [README.md](file:///C:/_DEV/SportCamComparator/README.md) i [README_EN.md](file:///C:/_DEV/SportCamComparator/README_EN.md) — dodana informacja o obsłudze telemetrii Insta360 Ace Pro.
- [LICENSE.txt](file:///C:/_DEV/SportCamComparator/LICENSE.txt) — informacja o pochodzeniu i licencjach kodu parsera (`SportCamHUD` MIT oraz `AdrianEddy/telemetry-parser` `MIT OR Apache-2.0`).

Istniejące kompozytory, enkodery GPU i kod natywnego eksportera C++ (`native/KomparatorGpuExporter`) nie wymagały żadnych zmian i nie były przebudowywane.

---

## 2. Wykorzystane fragmenty parsera SportCamHUD

Ze źródeł `https://github.com/malcerz/SportCamHUD` (`src/telemetry_insta360.py` i `tests/test_insta360_telemetry.py`) przeniesiono wyłącznie komponenty potrzebne do obsługi w SportCamComparator:

- stałe i sygnaturę trailera: `MAGIC` (`8db42d694ccc418790edff439fe026bf`), `FOOTER_SIZE = 72`, `RECORD_HEADER_SIZE = 6`, identyfikatory rekordów `REC_METADATA = 1`, `REC_EXPOSURE = 4`, `REC_AAA = 9`;
- odczyt stopki i tabeli rekordów przez `seek`: `read_trailer_footer()`, `has_insta360_trailer()`, `read_trailer_index()`, `_read_record()`, `Insta360TrailerError` (dziedziczący po `TelemetryError`);
- minimalny dekoder protobuf metadanych: `_varint()`, `_protobuf_fields()`, `decode_metadata()`, `read_metadata()` (pola: `camera_type`, `fw_version`, `creation_time`, `total_time`, `frame_rate`, `first_frame_timestamp`, `first_gps_timestamp`, `is_raw_gyro`);
- dekodery rekordów ekspozycji i ISO oraz walidację zegarów: `_timestamps()`, `regular_clock_mask()`, `_sorted_unique()`, `decode_exposure()`, `decode_iso()`;
- syntetyczne buildery MP4/trailera w testach (`tests/test_telemetry_insta360.py`).

**Pominięto celowo:** dekodowanie żyroskopu/akcelerometru (`decode_imu`), fuzję quaternionów (`fuse_attitude`), macierze orientacji i obrotu obiektywu, dekoder GPS (`decode_gps`) oraz zależności `src.telemetry_imu`. Rekord 3 (`Gyro`, 29,52 MB w testowanym MP4) nie jest wczytywany do pamięci.

### Rozwiązania specyficzne dla SportCamComparator

- **Synchronizacja osobnych zegarów ISO i ekspozycji (`Insta360Telemetry._build_samples`):** `AAAData` (rekord 9) zapisuje 1 wpis na klatkę wideo w ms na własnym zegarze od 0, natomiast `Exposure` (rekord 4) zapisuje czas migawki na zegarze sensora (często z kilkoma klatkami pre-roll przed `first_frame_timestamp`, tj. `t < 0`). Wszystkie nieujemne timestampy obu strumieni są łączone i sortowane, a brakująca wartość drugiego kanału jest dobierana przez najbliższy sąsiad (`np.searchsorted` z identyczną regułą remisów co `bisect_left` — uwzględniając próbki pre-roll ekspozycji dla `t = 0`).
- **Data i czas rozpoczęcia nagrania (`_resolve_start_datetime`):** Pole 7 w `ExtraMetadata` (`creation_time`, np. `20261204154427`) przechowuje czas lokalny zegara kamery. Jest on interpretowany bezpośrednio jako czas lokalny przez `datetime(...).astimezone()`, dzięki czemu zachowuje reguły DST (czas zimowy/letni dla danej daty) i nie ulega podwójnemu przesunięciu strefy czasowej. W razie braku pola używane są kolejno `first_gps_timestamp` (UTC → lokalny) oraz `mvhd` z kontenera MP4 (`_read_mp4_mvhd_creation_time`, kończący parsowanie przed trailerem).
- **Kolejność detekcji w `telemetry_factory.py`:** `has_insta360_trailer()` jest wywoływane przed `MP4Metadata()` (czyta wyłącznie ostatnie 72 bajty pliku).

---

## 3. Wyniki testów na rzeczywistych nagraniach (`F:\Insta\`)

Przeanalizowano oba rzeczywiste nagrania Insta360 z `F:\Insta\`:

| Parametr | `VID_20261204_154427_001.mp4` | `LRV_20261204_154427_001.lrv` |
| --- | --- | --- |
| Rozmiar pliku | 19 408 389 608 B (19,41 GB) | 870 483 432 B (0,87 GB) |
| Wideo / rotacja | HEVC 3840×2160, 29,97 fps, `-180°` | H.264 1280×720, 29,97 fps, `-180°` |
| Czas trwania | 1474,84 s (44 201 klatek) | 1474,84 s |
| Model / firmware | `Insta360 Ace Pro` / `v1.0.80_build1` | `Insta360 Ace Pro` / `v1.0.80_build1` |
| Próbki ISO (rekord 9) | 44 201 (`0.000..1474.737 s`, ISO 853–1609) | 44 201 (`0.000..1474.737 s`, ISO 853–1609) |
| Próbki ekspozycji (rekord 4) | 44 236 (`-0.148..1475.780 s`, `1/30`–`1/50`) | 44 236 (`-0.148..1475.780 s`, `1/30`–`1/50`) |
| Scalone próbki `TelemetrySample` | 88 432 (`0.000..1475.780 s`) | 88 432 (`0.000..1475.780 s`) |
| Odczytane bajty z dysku | 2 830 932 B (2,70 MiB = 0,0146% MP4) | 2 830 932 B (2,70 MiB) |
| Czas startu nagrania (`get_datetime_at(0)`) | `2026-12-04 15:44:27+01:00` | `2026-12-04 15:44:27+01:00` |
| Czas odczytu (`create_telemetry`) | **0,113 s** (bez `tracemalloc`) | **0,112 s** (bez `tracemalloc`) |
| Zużycie RAM | RSS +25,54 MiB (sterta Python: 20,93 MiB, szczyt 26,32 MiB) | RSS +14,69 MiB (sterta Python: 20,93 MiB, szczyt 26,33 MiB) |

Zgodność wartości w czasie dla `VID_20261204_154427_001.mp4`:
- **Początek (`0.000 s`):** `Insta360 Ace Pro | 2026-12-04  15:44:27 | TIME : 0.000s | ISO  : 981 | EXP  : 1/50`
- **Start+12,35 s (`12.350 s`):** `Insta360 Ace Pro | 2026-12-04  15:44:39 | TIME : 12.350s | ISO  : 934 | EXP  : 1/33`
- **Środek (`737.000 s`):** `Insta360 Ace Pro | 2026-12-04  15:56:43 | TIME : 737.000s | ISO  : 1607 | EXP  : 1/33`
- **Koniec (`1474.700 s`):** `Insta360 Ace Pro | 2026-12-04  16:09:01 | TIME : 1474.700s | ISO  : 1528 | EXP  : 1/33`
- Generowanie pełnego pliku ASS (44 201 klatek, 5 933 925 znaków): **0,28 s**.

Czas odczytu pozostałych kamer dla kontroli regresji:
- GoPro `F:\GoPro\2026-12-07\GX010492.MP4` (0,93 GB, 4 678 próbek): `3,2175 s` (`GPMFTelemetry`, `MISSION 1`).
- DJI `F:\DJI\DJI_20260928064217_0001_D.MP4` (14,98 GB, 62 218 próbek): odczyt bez zmian względem dotychczasowego `DJITelemetry`.

---

## 4. Testy porównawcze w GUI i eksport GPU

### Rzeczywiste okno Comparator (`MainWindow`, desktop Qt Quick)

Zweryfikowano asynchroniczne ładowanie telemetrii (bez blokowania GUI), wyliczanie przesunięcia czasowego, odtwarzanie oraz nakładki w układach **Lewo/Prawo** i **Góra/Dół**:

1. **Insta360 + GoPro** (`VID_20261204_154427_001.mp4` + `GX010492.MP4`) — offset `255003000 ms`, obie nakładki poprawne, obraz wyprostowany (`-180°`).
2. **Insta360 + DJI** (`VID_20261204_154427_001.mp4` + `DJI_20260928071657_0002_D.MP4`) — offset `-5822850000 ms`, obie nakładki poprawne w Lewo/Prawo i Góra/Dół.
3. **Insta360 + Insta360** (`VID_20261204_154427_001.mp4` + `LRV_20261204_154427_001.lrv`) — offset `0 ms`, identyczne nakładki na obu panelach w Lewo/Prawo i Góra/Dół.

### Rzeczywisty eksport GPU i weryfikacja klatek

Na dostępnym GPU **AMD Radeon (TM) Graphics** przez `prepare_export()` i `hevc_amf` (`AMD_AMF_LEGACY`, krótkie wycinki 2,5 s z pełnych nagrań źródłowych):

- **Insta360 + GoPro (`left_right`, audio=`both`):** wyeksportowano w `4,22 s`, wynik `3840×2160` HEVC `yuv420p` + AAC (`2,50 s`), rotacja `-180°` poprawnie znormalizowana (`hflip,vflip`), nakładki `Insta360 Ace Pro` oraz `MISSION 1` czytelne na wyekstrahowanej klatce PNG.
- **Insta360 + DJI (`top_bottom`, audio=`left`):** wyeksportowano w `4,35 s`, wynik `3840×2160` HEVC `yuv420p` + AAC (`2,50 s`), rotacja `-180°` poprawnie znormalizowana, nakładki `Insta360 Ace Pro` oraz `DJI Osmo Action 6` czytelne w układzie Góra/Dół.

Ścieżki `AMD_AMF_D3D11`, `NVIDIA_MODERN_FFMPEG`, `NVIDIA_D3D11`, `INTEL_QSV_D3D11`, `INTEL_QSV_LEGACY` oraz `CPU_X265` zweryfikowano w testach integracyjnych `prepare_export()` (sprawdzenie generowanego `compact_telemetry()` JSON oraz plików `.ass`), w tym z uszkodzonym trailerem (`NullTelemetry`).

---

## 5. Testy regresji

- `python -m compileall -q src tests` — **PASS**
- `python -m pytest tests -q` — **236 passed, 4 skipped** w `11,75 s` (wszystkie testy w `tests/`, w tym 11 testów z `tests/test_telemetry_insta360.py` i 10 z `tests/test_telemetry_dji.py`).

---

## 6. Ograniczenia

- Fizycznie zweryfikowano wyłącznie model **Insta360 Ace Pro** (firmware `v1.0.80_build1`). Inne modele Insta360 nie są deklarowane jako zweryfikowane bez testów na rzeczywistych nagraniach.
- Na stanowisku testowym nie było dostępnego GPU NVIDIA ani Intel QSV oraz nie budowano lokalnie `bin\KomparatorGpuExporter.exe`; dla D3D11, NVIDIA Modern, QSV i CPU zweryfikowano poprawność przygotowania konfiguracji `compact_telemetry()` oraz plików ASS w `prepare_export()`, natomiast pełny zapis wideo na GPU wykonano na koderze sprzętowym AMD AMF (`hevc_amf`).
