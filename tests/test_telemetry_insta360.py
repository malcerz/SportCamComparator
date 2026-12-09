"""Synthetic and integration tests for Insta360 trailer telemetry in SportCamComparator.

Builder helpers and trailer/record layout tests are adapted from SportCamHUD
``tests/test_insta360_telemetry.py`` (MIT).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import struct
import json
import subprocess
import sys
import threading
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import export_prepare
from export_prepare import compact_telemetry, prepare_export
from telemetry_dji import DJITelemetry
from telemetry_factory import NullTelemetry, create_telemetry
import telemetry_insta360 as ins
from telemetry_mp4 import TelemetryError


# ── Synthetic file builders ────────────────────────────────────────────────

def _varint(v: int) -> bytes:
    out = bytearray()
    v &= (1 << 64) - 1
    while True:
        b = v & 0x7F
        v >>= 7
        out.append(b | (0x80 if v else 0))
        if not v:
            return bytes(out)


def _pb_int(tag: int, v: int) -> bytes:
    return _varint(tag << 3) + _varint(v)


def _pb_bytes(tag: int, b: bytes) -> bytes:
    return _varint(tag << 3 | 2) + _varint(len(b)) + b


def metadata_record(
    model: str = "Insta360 Ace Pro",
    fw: str = "v1.0.80_build1",
    creation_time: int | None = 20261204073215,
    raw: bool = True,
    first_frame_us: int = 1_000_000,
    first_gps_ms: int | None = None,
) -> bytes:
    out = _pb_bytes(1, b"SERIAL-SECRET")
    if model:
        out += _pb_bytes(2, model.encode())
    if fw:
        out += _pb_bytes(3, fw.encode())
    if creation_time is not None:
        out += _pb_int(7, creation_time)
    out += _pb_int(10, 12) + _pb_int(20, 30)
    out += _pb_int(24, first_frame_us)
    if first_gps_ms is not None:
        out += _pb_int(36, first_gps_ms)
    if raw:
        out += _pb_int(62, 1)
    return out


def exposure_record(ts_us: np.ndarray, shutter: np.ndarray) -> bytes:
    arr = np.zeros(len(ts_us), dtype=[("t", "<u8"), ("v", "<f8")])
    arr["t"] = ts_us
    arr["v"] = shutter
    return arr.tobytes()


def aaa_record(t_ms: np.ndarray, iso: np.ndarray) -> bytes:
    arr = np.zeros(
        len(t_ms),
        dtype=[("t", "<u4"), ("ev", "<f4"), ("exp", "<f4"), ("stat", "<u4"),
               ("luma", "<u4"), ("tmp", "<u4", (7,))],
    )
    arr["t"] = t_ms
    arr["luma"] = ((np.asarray(iso, dtype=np.int64) * 64 // 100) << 19).astype(np.uint32)
    return arr.tobytes()


def _box(typ: bytes, body: bytes) -> bytes:
    return struct.pack(">I4s", 8 + len(body), typ) + body


def mp4_bytes(mvhd_created_utc: datetime | None = None) -> bytes:
    created = 0
    if mvhd_created_utc is not None:
        epoch = datetime(1904, 1, 1, tzinfo=timezone.utc)
        created = int((mvhd_created_utc - epoch).total_seconds())
    mvhd = bytes([0, 0, 0, 0]) + struct.pack(">IIII", created, created, 30000, 60000)
    mdhd = bytes([0, 0, 0, 0]) + struct.pack(">IIII", created, created, 30000, 60000)
    tkhd = bytes(4) + bytes(8) + struct.pack(">I", 1) + bytes(8) + bytes(8) + bytes(8) + bytes(36) + struct.pack(">II", 3840 << 16, 2160 << 16)
    hdlr = bytes(8) + b"vide" + bytes(12) + b"\0"
    stsd = bytes(4) + struct.pack(">I", 1) + _box(b"hvc1", bytes(12))
    stbl = _box(b"stsd", stsd)
    trak = _box(b"trak", _box(b"tkhd", tkhd) + _box(b"mdia", _box(b"mdhd", mdhd) + _box(b"hdlr", hdlr) + _box(b"minf", _box(b"stbl", stbl))))
    return _box(b"ftyp", b"isom" + bytes(4)) + _box(b"moov", _box(b"mvhd", mvhd) + trak) + _box(b"mdat", bytes(64))


def trailer_bytes(records: list[tuple[int, int, bytes]], version: int = 3) -> bytes:
    body = bytearray()
    table = bytearray()
    for rid, fmt, data in records:
        table += struct.pack("<BBII", rid, fmt, len(data), len(body))
        body += data + struct.pack("<BBI", fmt, rid, len(data))
    body += table + struct.pack("<BBI", 0, 0, len(table))
    extra = len(body) + ins.FOOTER_SIZE
    return bytes(body) + bytes(32) + struct.pack("<II", extra, version) + ins.MAGIC


def write_clip(
    tmp_path: Path,
    name: str = "clip.mp4",
    *,
    metadata: bytes | None = None,
    include_metadata: bool = True,
    exp_ts: np.ndarray | None = None,
    exp_vals: np.ndarray | None = None,
    include_exp: bool = True,
    aaa_ts: np.ndarray | None = None,
    aaa_iso: np.ndarray | None = None,
    include_aaa: bool = True,
    mvhd_created_utc: datetime | None = None,
    extra_padding_before_trailer: bytes = b"",
) -> Path:
    records = []
    if include_metadata:
        records.append((1, 1, metadata if metadata is not None else metadata_record()))
    if include_exp:
        ets = exp_ts if exp_ts is not None else (1_000_000 + np.arange(60) * 33_333).astype(np.uint64)
        evals = exp_vals if exp_vals is not None else np.full(len(ets), 1.0 / 240.0)
        records.append((4, 0, exposure_record(ets, evals)))
    if include_aaa:
        ats = aaa_ts if aaa_ts is not None else (4610 + np.arange(60) * 33).astype(np.uint32)
        aiso = aaa_iso if aaa_iso is not None else np.linspace(100, 1600, len(ats)).round()
        records.append((9, 0, aaa_record(ats, aiso)))
    path = tmp_path / name
    path.write_bytes(mp4_bytes(mvhd_created_utc) + extra_padding_before_trailer + trailer_bytes(records))
    return path


# ── Detection & MP4Metadata ordering ───────────────────────────────────────

def test_detection_by_content_not_name(tmp_path):
    # Extra non-box padding before trailer ensures MP4Metadata would choke if called first.
    clip = write_clip(tmp_path, "renamed_GOPRO.MOV", extra_padding_before_trailer=b"\xff\xfe\xfd\xfc" * 4)
    plain = tmp_path / "VID_20261204_insta360.mp4"
    plain.write_bytes(mp4_bytes())
    tiny = tmp_path / "tiny.mp4"
    tiny.write_bytes(ins.MAGIC)

    assert ins.has_insta360_trailer(clip)
    assert not ins.has_insta360_trailer(plain)
    assert not ins.has_insta360_trailer(tiny)

    with patch("subprocess.Popen", side_effect=AssertionError("External decoder used")):
        prov = create_telemetry(clip)
    assert isinstance(prov, ins.Insta360Telemetry)
    assert prov.camera_name == "Insta360 Ace Pro"
    assert isinstance(create_telemetry(plain), NullTelemetry)


def test_only_needed_records_are_read_via_seek(tmp_path):
    # Add a huge fake Gyro record (rid=3) filled with sentinel bytes; verify it is never read.
    fake_gyro = b"GYRO" * 2048
    records = [
        (3, 0, fake_gyro),
        (1, 1, metadata_record()),
        (4, 0, exposure_record((1_000_000 + np.arange(10) * 33_333).astype(np.uint64), np.full(10, 1 / 240.0))),
        (9, 0, aaa_record((1000 + np.arange(10) * 33).astype(np.uint32), np.full(10, 400))),
    ]
    clip = tmp_path / "with_gyro.mp4"
    clip.write_bytes(mp4_bytes() + trailer_bytes(records))
    prov = ins.Insta360Telemetry(clip)
    assert prov.benchmark["bytes_read"] < len(fake_gyro)


# ── Separate clocks, unequal sample counts & bisect lookup ─────────────────

def test_separate_clocks_and_unequal_counts(tmp_path):
    # Exposure: 90 samples at 30 Hz starting with pre-roll at -0.066s (t_exp < 0)
    exp_ts = (1_000_000 - 66_666 + np.arange(90) * 33_333).astype(np.uint64)
    exp_vals = np.where(np.arange(90) < 45, 1.0 / 120.0, 1.0 / 480.0)
    # ISO (AAAData): 30 samples at 10 Hz (0.0 .. 2.9s)
    aaa_ts = (5000 + np.arange(30) * 100).astype(np.uint32)
    aaa_iso = np.where(np.arange(30) < 15, 200, 800)

    clip = write_clip(tmp_path, exp_ts=exp_ts, exp_vals=exp_vals, aaa_ts=aaa_ts, aaa_iso=aaa_iso)
    prov = create_telemetry(clip)
    assert isinstance(prov, ins.Insta360Telemetry)
    assert prov.benchmark["iso_samples"] == 30
    assert prov.benchmark["exposure_samples"] == 90
    assert prov.timestamps == sorted(prov.timestamps)
    assert prov.timestamps[0] >= 0.0

    # At t=0.0s (first frame): pre-roll/early exposure 1/120, ISO 200
    s0 = prov.get_at(0.0)
    assert s0.iso == 200
    assert s0.exposure == pytest.approx(1.0 / 120.0)

    # At t=2.0s: exposure switched to 1/480, ISO switched to 800
    s2 = prov.get_at(2.0)
    assert s2.iso == 800
    assert s2.exposure == pytest.approx(1.0 / 480.0)

    # Clamping beyond range
    assert prov.get_at(-5.0).iso == 200
    assert prov.get_at(999.0).iso == 800


# ── Datetime, UTC, Winter/Summer DST, no double timezone offset ────────────

def test_datetime_local_no_double_offset_winter_and_summer(tmp_path):
    # Winter (Dec 4, 2026 07:32:15 local)
    winter_clip = write_clip(
        tmp_path,
        "winter.mp4",
        metadata=metadata_record(creation_time=20261204073215),
    )
    pw = create_telemetry(winter_clip)
    dtw = pw.get_datetime_at(0)
    assert dtw is not None
    assert dtw.tzinfo is not None
    assert (dtw.year, dtw.month, dtw.day, dtw.hour, dtw.minute, dtw.second) == (2026, 12, 4, 7, 32, 15)
    # Must match local timezone interpretation of that wall clock without adding another offset
    expected_winter = datetime(2026, 12, 4, 7, 32, 15).astimezone()
    assert dtw == expected_winter
    assert pw.get_datetime_at(12.35) == expected_winter + timedelta(seconds=12.35)

    # Summer (July 15, 2026 18:05:40 local) -> DST offset for July must apply, still no double offset
    summer_clip = write_clip(
        tmp_path,
        "summer.mp4",
        metadata=metadata_record(creation_time=20260715180540),
    )
    ps = create_telemetry(summer_clip)
    dts = ps.get_datetime_at(0)
    expected_summer = datetime(2026, 7, 15, 18, 5, 40).astimezone()
    assert dts == expected_summer
    assert (dts.year, dts.month, dts.day, dts.hour, dts.minute, dts.second) == (2026, 7, 15, 18, 5, 40)

    # Sync check against a UTC-derived timestamp (like GoPro GPSU / DJI mvhd) for the exact same summer instant
    utc_summer = expected_summer.astimezone(timezone.utc)
    assert abs((dts - utc_summer).total_seconds()) < 1e-6


def test_datetime_fallbacks(tmp_path):
    # Fallback 1: first_gps_timestamp when creation_time missing
    gps_utc = datetime(2026, 8, 10, 12, 0, 0, tzinfo=timezone.utc)
    clip_gps = write_clip(
        tmp_path,
        "gps_ts.mp4",
        metadata=metadata_record(creation_time=0, first_gps_ms=int(gps_utc.timestamp() * 1000)),
    )
    assert create_telemetry(clip_gps).get_datetime_at(0) == gps_utc.astimezone()

    # Fallback 2: MP4 mvhd when metadata timestamps missing
    mvhd_utc = datetime(2026, 5, 1, 9, 30, 0, tzinfo=timezone.utc)
    clip_mvhd = write_clip(
        tmp_path,
        "mvhd_ts.mp4",
        metadata=metadata_record(creation_time=0, first_gps_ms=None),
        mvhd_created_utc=mvhd_utc,
    )
    assert create_telemetry(clip_mvhd).get_datetime_at(0) == mvhd_utc.astimezone()

    # Fallback 3: no datetime anywhere -> None, overlay omits datetime line
    clip_nodt = write_clip(
        tmp_path,
        "nodt.mp4",
        metadata=metadata_record(creation_time=0, first_gps_ms=None),
        mvhd_created_utc=None,
    )
    p_nodt = create_telemetry(clip_nodt)
    assert p_nodt.get_datetime_at(0) is None
    assert "TIME :" in p_nodt.get_overlay_text(0)


# ── Overlay format, ASS & compact_telemetry ────────────────────────────────

def test_overlay_ass_and_compact_telemetry(tmp_path):
    # ISO 400 = (400 * 64 // 100) << 19 = 256 << 19; note integer truncation gives exact 400
    clip = write_clip(
        tmp_path,
        metadata=metadata_record(creation_time=20261204073215),
        exp_ts=(1_000_000 + np.arange(400) * 33_333).astype(np.uint64),
        exp_vals=np.full(400, 1.0 / 240.0),
        aaa_ts=(4610 + np.arange(400) * 33).astype(np.uint32),
        aaa_iso=np.full(400, 400),
    )
    prov = create_telemetry(clip)
    text = prov.get_overlay_text(12.35)
    assert text == (
        "Insta360 Ace Pro\n"
        "2026-12-04  07:32:27\n"
        "TIME : 12.350s\n"
        "ISO  : 400\n"
        "EXP  : 1/240"
    )
    ass = prov.generate_ass(0.5, fps=10.0)
    assert "Dialogue: 0,0:00:00.00,0:00:00.10,Telemetry,,0,0,0,," in ass
    assert prov.get_overlay_text(0.0).replace("\n", "\\N") in ass

    compact = compact_telemetry(prov)
    assert compact["camera"] == "Insta360 Ace Pro"
    assert compact["start_datetime"].startswith("2026-12-04T07:32:15")
    assert len(compact["samples"]) == len(prov.samples)
    assert all(compact["samples"][i][0] <= compact["samples"][i + 1][0] for i in range(len(compact["samples"]) - 1))


def test_bursty_aaa_consistency_preview_ass_d3d11(tmp_path):
    """Preview, ASS, and D3D11 compact_telemetry lookup must yield identical ISO/EXP."""
    from bisect import bisect_left

    n_frames = 120
    fps = 30000.0 / 1001.0
    # Exposure with 5 pre-roll + 120 frames + 10 post-roll
    exp_ts = (3_633_920 - 5 * 33_366 + np.arange(n_frames + 15) * 33_366).astype(np.uint64)
    exp_vals = np.where(np.arange(n_frames + 15) % 20 < 10, 1.0 / 50.0, 1.0 / 33.35)
    # Realistic 2-sample burst AAAData timestamps (alternating ~7 ms / ~59 ms gaps)
    deltas = np.tile([7, 59], n_frames // 2)[: n_frames - 1]
    aaa_ts = (4610 + np.concatenate([[0], np.cumsum(deltas)])).astype(np.uint32)
    aaa_iso = (900 + np.arange(n_frames) * 5).astype(np.int64)

    clip = write_clip(
        tmp_path,
        "bursty.mp4",
        metadata=metadata_record(creation_time=20261204154427, first_frame_us=3_633_920),
        exp_ts=exp_ts,
        exp_vals=exp_vals,
        aaa_ts=aaa_ts,
        aaa_iso=aaa_iso,
    )
    prov = create_telemetry(clip)
    assert isinstance(prov, ins.Insta360Telemetry)

    duration = n_frames / fps
    ass = prov.generate_ass(duration, fps=fps)
    ass_lines = [ln for ln in ass.splitlines() if ln.startswith("Dialogue: ")]
    compact = compact_telemetry(prov)
    c_samples = compact["samples"]
    c_ts = [row[0] for row in c_samples]

    def d3d11_lookup(t_sec: float):
        idx = bisect_left(c_ts, max(0.0, t_sec))
        if idx == len(c_samples):
            idx -= 1
        elif idx and max(0.0, t_sec) - c_ts[idx - 1] <= c_ts[idx] - max(0.0, t_sec):
            idx -= 1
        return c_samples[idx][1], c_samples[idx][2]

    for i, dialogue in enumerate(ass_lines):
        t = i / fps
        preview_text = prov.get_overlay_text(t)
        ass_payload = dialogue.rsplit(",,", 1)[-1].replace("\\N", "\n")
        assert ass_payload == preview_text

        s = prov.get_at(t)
        d_iso, d_exp = d3d11_lookup(t)
        assert d_iso == s.iso
        assert d_exp == s.exposure


def test_same_clock_anchoring_and_unavailable_start_iso(tmp_path):
    """When AAAData shares the camera clock and starts ~1s late, initial ISO is None."""
    n_frames = 120
    first_us = 10_000_000  # 10.000 s
    # Exposure covers pre-roll + 120 frames + 10 post-roll (t = -0.10 .. +4.26 s)
    exp_ts = (first_us - 3 * 33_366 + np.arange(n_frames + 13) * 33_366).astype(np.uint64)
    exp_vals = np.full(len(exp_ts), 1.0 / 50.0)
    # AAAData shares clock, starts +1.000 s after first_frame_timestamp, runs into post-roll
    aaa_ts = (11_000 + np.arange(n_frames) * 33).astype(np.uint32)
    aaa_iso = np.where(np.arange(n_frames) < 30, 1000, 1600)

    clip = write_clip(
        tmp_path,
        "shared_clock_no_jumps.mp4",
        metadata=metadata_record(creation_time=20261208154158, first_frame_us=first_us),
        exp_ts=exp_ts,
        exp_vals=exp_vals,
        aaa_ts=aaa_ts,
        aaa_iso=aaa_iso,
    )
    prov = create_telemetry(clip)
    assert isinstance(prov, ins.Insta360Telemetry)
    assert prov.benchmark["iso_alignment"]["mode"] == "first_frame_timestamp"

    # Before AAAData starts (~1.0 s), ISO must be unavailable (None), not fabricated
    s_early = prov.get_at(0.5)
    assert s_early.iso is None
    assert s_early.exposure == pytest.approx(1.0 / 50.0)
    txt_early = prov.get_overlay_text(0.5)
    assert "EXP  : 1/50" in txt_early and "ISO  : N/A" in txt_early and "None" not in txt_early

    # After AAAData starts (t = 1.1 s -> aaa index ~3 -> ISO 1000; t = 2.5 s -> aaa index ~45 -> ISO 1600)
    assert prov.get_at(1.1).iso == 1000
    assert prov.get_at(2.5).iso == 1600


def test_15hz_burst_xcorr_residual_offset_correction(tmp_path):
    """15 Hz bursty AAAData with residual offset aligns to Exposure shutter transitions."""
    n_frames = 360
    first_us = 3_633_920
    frame_us = 33_367
    exp_ts = (first_us - 5 * frame_us + np.arange(n_frames + 35) * frame_us).astype(np.uint64)
    # Build 8 sharp shutter steps (1/33.3 -> 1/50 -> 1/100 -> 1/33.3 ...)
    f_idx = np.arange(len(exp_ts)) - 5
    exp_vals = np.full(len(exp_ts), 1.0 / 33.35)
    iso_true = np.full(len(exp_ts), 1000, dtype=np.int64)
    for start, end, mult in [(60, 90, 1.5), (120, 150, 2.0), (180, 210, 1.5), (240, 270, 2.0), (300, 330, 1.5)]:
        mask = (f_idx >= start) & (f_idx < end)
        exp_vals[mask] = 1.0 / (33.35 * mult)
        iso_true[mask] = int(round(1000 * mult))

    # AAAData starts 30 frames late (~1.001 s) AND has -100 ms residual offset (firmware-like latency)
    # Logged in 15 Hz 2-sample bursts (~7 ms within pair, ~59.7 ms between pairs)
    aaa_start_frame = 30
    residual_ms = -100.0
    deltas = np.tile([7.0, 59.733], n_frames // 2)[: n_frames - 1]
    t_base_ms = first_us / 1000.0 + aaa_start_frame * (frame_us / 1000.0) + residual_ms
    aaa_t_ms = np.rint(t_base_ms + np.concatenate([[0.0], np.cumsum(deltas)])).astype(np.uint32)
    # Sample ground-truth ISO at the true frame corresponding to each AAAData entry
    true_f = np.clip(aaa_start_frame + np.arange(n_frames), 0, n_frames - 1)
    aaa_iso = iso_true[5 + true_f]

    clip = write_clip(
        tmp_path,
        "bursty_xcorr.mp4",
        metadata=metadata_record(creation_time=20261204154427, first_frame_us=first_us),
        exp_ts=exp_ts,
        exp_vals=exp_vals,
        aaa_ts=aaa_t_ms,
        aaa_iso=aaa_iso,
    )
    prov = create_telemetry(clip)
    assert isinstance(prov, ins.Insta360Telemetry)
    align = prov.benchmark["iso_alignment"]
    assert align["mode"] == "exposure_xcorr_15hz"
    assert align["is_bursty"] is True
    assert 80.0 <= align["lag_ms"] <= 120.0

    # Check ISO inside each shutter step (midpoint of each step) matches compensated ISO
    for start, end, mult in [(60, 90, 1.5), (120, 150, 2.0), (180, 210, 1.5), (240, 270, 2.0), (300, 330, 1.5)]:
        t_mid = ((start + end) // 2) * (frame_us / 1_000_000.0)
        assert prov.get_at(t_mid).iso == pytest.approx(round(1000 * mult), abs=20)




# ── Damaged, missing, invalid timestamps & cancellation ────────────────────

def test_damaged_trailer_graceful_fallback(tmp_path):
    good = write_clip(tmp_path, "good.mp4").read_bytes()

    # 1. Corrupt extra_size pointing before start of file
    bad_size = bytearray(good)
    struct.pack_into("<I", bad_size, len(bad_size) - 40, len(bad_size) + 123)
    p1 = tmp_path / "bad_size.mp4"
    p1.write_bytes(bytes(bad_size))
    with pytest.raises(ins.Insta360TrailerError):
        ins.Insta360Telemetry(p1)
    assert isinstance(create_telemetry(p1), NullTelemetry)

    # 2. Truncated trailer body while footer magic remains intact
    p2 = tmp_path / "truncated.mp4"
    p2.write_bytes(good[:120] + good[-(ins.FOOTER_SIZE + 200):])
    with pytest.raises(ins.Insta360TrailerError):
        ins.Insta360Telemetry(p2)
    assert isinstance(create_telemetry(p2), NullTelemetry)


def test_missing_or_corrupt_individual_records(tmp_path):
    # Only ISO (Exposure missing)
    p_iso_only = write_clip(tmp_path, "iso_only.mp4", include_exp=False)
    prov1 = create_telemetry(p_iso_only)
    assert isinstance(prov1, ins.Insta360Telemetry)
    assert len(prov1.samples) == 60
    assert prov1.samples[0].exposure is None
    t1 = prov1.get_overlay_text(0.5)
    assert "ISO  :" in t1 and "EXP  : N/A" in t1 and "None" not in t1

    # Only Exposure (AAAData missing)
    p_exp_only = write_clip(tmp_path, "exp_only.mp4", include_aaa=False)
    prov2 = create_telemetry(p_exp_only)
    assert isinstance(prov2, ins.Insta360Telemetry)
    assert len(prov2.samples) == 60
    assert prov2.samples[0].iso is None
    t2 = prov2.get_overlay_text(0.5)
    assert "EXP  : 1/240" in t2 and "ISO  : N/A" in t2 and "None" not in t2

    # Missing both Exposure & ISO -> empty samples, valid playback/export contract
    p_empty = write_clip(tmp_path, "no_records.mp4", include_exp=False, include_aaa=False)
    prov3 = create_telemetry(p_empty)
    assert isinstance(prov3, ins.Insta360Telemetry)
    assert prov3.samples == []
    assert prov3.get_overlay_text(0.0) == "Brak danych telemetrii"
    assert prov3.generate_ass(1.0) == ""
    assert compact_telemetry(prov3)["samples"] == []

    # Corrupt Metadata record while AAAData is intact -> camera defaults to 'Insta360'
    p_bad_meta = write_clip(tmp_path, "bad_meta.mp4", metadata=b"\xff\xff\xff", include_exp=False)
    prov4 = create_telemetry(p_bad_meta)
    assert isinstance(prov4, ins.Insta360Telemetry)
    assert prov4.camera_name == "Insta360"
    assert len(prov4.samples) == 60


def test_invalid_timestamps_and_values_filtered(tmp_path):
    # AAA timestamps decreasing / repeated -> dropped; Exposure has NaN & negative shutter -> dropped
    bad_aaa_ts = np.array([5000, 4000, 3000, 2000, 1000, 1000], dtype=np.uint32)
    bad_exp_ts = (1_000_000 + np.arange(10) * 33_333).astype(np.uint64)
    bad_exp_vals = np.array([np.nan, -0.01, 0.0, 100.0, 1/250, 1/250, 1/250, 1/250, 1/250, 1/250])

    clip = write_clip(
        tmp_path,
        "invalid_ts.mp4",
        exp_ts=bad_exp_ts,
        exp_vals=bad_exp_vals,
        aaa_ts=bad_aaa_ts,
        aaa_iso=np.full(6, 400),
    )
    prov = create_telemetry(clip)
    assert isinstance(prov, ins.Insta360Telemetry)
    assert len(prov.samples) == 6
    assert all(s.iso is None for s in prov.samples)
    assert all(s.exposure == pytest.approx(1 / 250) for s in prov.samples)


def test_cancellation(tmp_path):
    clip = write_clip(tmp_path)
    ev = threading.Event()
    ev.set()
    with pytest.raises(TelemetryError, match="Anulowano"):
        ins.Insta360Telemetry(clip, cancel_event=ev)
    with pytest.raises(TelemetryError, match="Anulowano"):
        create_telemetry(clip, cancel_event=ev)


def test_prepare_export_all_backends_and_damaged_fallback(tmp_path, monkeypatch):
    clip1 = write_clip(tmp_path, "insta1.mp4", metadata=metadata_record(creation_time=20261204073215))
    clip2 = write_clip(tmp_path, "insta2.mp4", metadata=metadata_record(creation_time=20261204073215))
    good_bytes = clip2.read_bytes()
    bad_clip = tmp_path / "bad_trailer.mp4"
    bad_tail = bytearray(good_bytes)
    struct.pack_into("<I", bad_tail, len(bad_tail) - 40, len(bad_tail) + 500)
    bad_clip.write_bytes(bytes(bad_tail))

    p1 = create_telemetry(clip1)
    p2 = create_telemetry(clip2)
    p_bad = create_telemetry(bad_clip)
    assert isinstance(p1, ins.Insta360Telemetry)
    assert isinstance(p_bad, NullTelemetry)

    ffprobe_payload = json.dumps({
        "format": {"duration": "2.0"},
        "streams": [
            {"codec_type": "video", "width": 3840, "height": 2160, "avg_frame_rate": "30000/1001"},
            {"codec_type": "audio", "codec_name": "aac"},
        ],
    })
    monkeypatch.setattr(subprocess, "run", lambda *_a, **_k: MagicMock(returncode=0, stdout=ffprobe_payload, stderr=""))
    monkeypatch.setattr(export_prepare, "resolve_export_helper", lambda *_a, **_k: (Path(__file__).resolve(), None))
    monkeypatch.setattr(export_prepare, "probe_gpu_exporter", lambda *_a, **_k: (True, "ok", {}))
    monkeypatch.setattr(export_prepare, "probe_legacy_encoder", lambda *_a, **_k: True)
    monkeypatch.setattr(export_prepare, "probe_encoder_limit", lambda *_a, **_k: (3840, 2160))

    base_opts = {
        "layout": "left_right",
        "audio": "both",
        "bitrate": 20.0,
        "preset": "balanced",
        "offset": 0,
        "overlay": True,
        "overlay_font_scale": 1.0,
        "overlay_opacity": 1.0,
        "playback_speed": 1,
        "dual_4k": False,
        "pad_to_16_9": True,
        "export_preview": False,
        "output": str(tmp_path / "out.mp4"),
    }

    # 1. D3D11 paths: AMD AMF, NVIDIA, Intel QSV (including damaged fallback NullTelemetry)
    for hw, expected_backend in [("AMD AMF", "AMD_AMF_D3D11"), ("NVIDIA", "NVIDIA_D3D11"), ("Intel QSV", "INTEL_QSV_D3D11")]:
        monkeypatch.setattr(export_prepare.nvidia_modern, "probe_nvidia_modern", lambda *_a, **_k: (False, "off"))
        out_dir = tmp_path / f"d3d_{expected_backend}"
        out_dir.mkdir()
        kind, _exe, args, _dur, backend = prepare_export({**base_opts, "hw": hw, "backend": 1}, (p1, p_bad), out_dir)
        assert kind == "d3d11" and backend == expected_backend
        cfg = json.loads(Path(args[1]).read_text(encoding="utf-8"))
        assert cfg["telemetry1"]["camera"] == "Insta360 Ace Pro"
        assert len(cfg["telemetry1"]["samples"]) == len(p1.samples)
        assert cfg["telemetry2"]["samples"] == []

    # 2. NVIDIA Modern (AUTO with Modern probe PASS)
    monkeypatch.setattr(export_prepare.nvidia_modern, "probe_nvidia_modern", lambda *_a, **_k: (True, "ok"))
    mod_dir = tmp_path / "nv_modern"
    mod_dir.mkdir()
    kind, _exe, args, _dur, backend = prepare_export({**base_opts, "hw": "NVIDIA", "backend": 0}, (p1, p2), mod_dir)
    assert kind == "legacy" and backend == "NVIDIA_MODERN_FFMPEG"
    assert (mod_dir / "overlay1.ass").is_file() and "Insta360 Ace Pro" in (mod_dir / "overlay1.ass").read_text(encoding="utf-8")

    # 3. Legacy FFmpeg & CPU paths: AMD_AMF_LEGACY, INTEL_QSV_LEGACY, CPU_X265
    for hw, expected_backend in [("AMD AMF", "AMD_AMF_LEGACY"), ("Intel QSV", "INTEL_QSV_LEGACY"), ("CPU", "CPU_X265")]:
        leg_dir = tmp_path / f"leg_{expected_backend}"
        leg_dir.mkdir()
        kind, _exe, args, _dur, backend = prepare_export({**base_opts, "hw": hw, "backend": 2}, (p1, p_bad), leg_dir)
        assert kind == "legacy" and backend == expected_backend
        assert "overlay1.ass" in " ".join(args)
        assert "overlay2.ass" not in " ".join(args)  # NullTelemetry produces empty ASS -> skipped cleanly

