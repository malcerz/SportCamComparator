"""Native Insta360 trailer telemetry reader for SportCamComparator.

Ported from SportCamHUD (https://github.com/malcerz/SportCamHUD, MIT),
``src/telemetry_insta360.py`` — limited to trailer detection, camera metadata,
start timestamp, per-frame ISO (record 9) and shutter exposure (record 4).
Record layouts and timestamp rules follow AdrianEddy/telemetry-parser
(``src/insta360``, MIT OR Apache-2.0).

Insta360 cameras (Ace Pro, etc.) append a binary trailer to MP4/LRV files:
records, a record table (record 0) and a 72-byte footer ending with the magic
``8db42d694ccc418790edff439fe026bf``. Detection is by file content, never by
filename or extension. Only the needed trailer records are read via seek; the
multi-gigabyte video data and gyroscope records are never loaded into memory.
"""

from __future__ import annotations

from bisect import bisect_left
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import struct
import time
from typing import Any

import numpy as np

from telemetry_gpmf import GPMFTelemetry, TelemetrySample
from telemetry_mp4 import TelemetryError, boxes, children, clock_header

MAGIC = b"8db42d694ccc418790edff439fe026bf"
FOOTER_SIZE = 32 + 4 + 4 + 32  # padding, extra_size, version, magic
RECORD_HEADER_SIZE = 6  # format(u8) id(u8) size(u32), stored after each record
VERIFIED_MODELS = frozenset({"Insta360 Ace Pro"})

MAX_METADATA_RECORD = 1 << 20
MAX_CLIP_S = 48 * 3600.0
EXPOSURE_MAX_GAP_S = 1.0
AAA_MAX_GAP_MS = 1000.0
AAA_BURST_GAP_MS = 25.0
AAA_LEAD_TOLERANCE_S = 0.040
AAA_XCORR_WINDOW_S = 0.500
AAA_XCORR_SEARCH_S = 0.300
AAA_XCORR_STEP_S = 0.002
AAA_XCORR_HALF_WIDTH_S = 0.040
AAA_JUMP_THRESHOLD_EV = 0.25

REC_METADATA, REC_EXPOSURE, REC_AAA = 1, 4, 9
RECORD_NAMES = {
    0: "Offsets", 1: "Metadata", 2: "Thumbnail", 3: "Gyro", 4: "Exposure", 5: "ThumbnailExt",
    6: "TimelapseTimestamp", 7: "Gps", 8: "StarNum", 9: "AAAData", 10: "Anchors",
    11: "AAASimulation", 12: "ExposureSecondary", 13: "Magnetic", 14: "Euler", 15: "SecGyro",
    16: "Speed", 17: "TBox", 18: "Editor", 24: "TimelapseQuat", 25: "Quaternion",
    51: "OnlineQuaternion", 53: "SensorTemperature",
}


class Insta360TrailerError(TelemetryError):
    """The file ends with the Insta360 magic but its record table is unusable."""


def _check_cancel(cancel_event) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise TelemetryError("Anulowano odczyt telemetrii Insta360.")


# ── Trailer ────────────────────────────────────────────────────────────────

def read_trailer_footer(path: Path | str) -> dict[str, int] | None:
    """Footer of the Insta360 trailer, or None when the file has none (72 bytes read)."""
    try:
        size = os.path.getsize(path)
        if size < FOOTER_SIZE:
            return None
        with open(path, "rb", buffering=0) as f:
            f.seek(size - FOOTER_SIZE)
            footer = f.read(FOOTER_SIZE)
    except OSError:
        return None
    if len(footer) != FOOTER_SIZE or footer[-32:] != MAGIC:
        return None
    extra_size, version = struct.unpack_from("<II", footer, 32)
    return {"file_size": size, "extra_size": int(extra_size), "version": int(version)}


def has_insta360_trailer(path: Path | str) -> bool:
    return read_trailer_footer(path) is not None


def read_trailer_index(path: Path | str, cancel_event=None) -> dict[str, Any]:
    """Record table of the trailer; every entry is checked against its own record header.

    Raises :class:`Insta360TrailerError` for a truncated or inconsistent trailer.
    A record whose header disagrees with the table is kept with ``valid=False``
    and is never decoded (as in telemetry-parser).
    """
    _check_cancel(cancel_event)
    footer = read_trailer_footer(path)
    if footer is None:
        raise Insta360TrailerError("Brak trailera Insta360.")
    size, extra = footer["file_size"], footer["extra_size"]
    if not FOOTER_SIZE + RECORD_HEADER_SIZE <= extra <= size:
        raise Insta360TrailerError(f"Nieprawidłowy rozmiar trailera Insta360: {extra}")
    extra_start = size - extra
    records: dict[int, dict[str, Any]] = {}
    bytes_read = FOOTER_SIZE
    with open(path, "rb", buffering=0) as f:
        f.seek(size - FOOTER_SIZE - RECORD_HEADER_SIZE)
        head = f.read(RECORD_HEADER_SIZE)
        bytes_read += len(head)
        if len(head) != RECORD_HEADER_SIZE:
            raise Insta360TrailerError("Obcięty nagłówek tabeli rekordów Insta360.")
        _fmt, rid, rsize = struct.unpack("<BBI", head)
        if rid != 0 or not 0 < rsize <= extra - FOOTER_SIZE - RECORD_HEADER_SIZE:
            raise Insta360TrailerError("Brak tabeli rekordów na końcu trailera Insta360.")
        f.seek(size - FOOTER_SIZE - RECORD_HEADER_SIZE - rsize)
        table = f.read(rsize)
        bytes_read += len(table)
        if len(table) != rsize:
            raise Insta360TrailerError("Obcięta tabela rekordów Insta360.")
        for pos in range(0, len(table) - 9, 10):
            _check_cancel(cancel_event)
            eid, efmt, esize, eoff = struct.unpack_from("<BBII", table, pos)
            if eid == 0:
                continue
            ok = eoff + esize + RECORD_HEADER_SIZE <= extra
            if ok:
                f.seek(extra_start + eoff + esize)
                rh = f.read(RECORD_HEADER_SIZE)
                bytes_read += len(rh)
                ok = len(rh) == RECORD_HEADER_SIZE and struct.unpack("<BBI", rh)[1:] == (eid, esize)
            records[eid] = {
                "name": RECORD_NAMES.get(eid, f"record_{eid}"),
                "format": efmt,
                "offset": extra_start + eoff,
                "size": esize,
                "valid": bool(ok),
            }
    if not records:
        raise Insta360TrailerError("Pusta tabela rekordów Insta360.")
    return {**footer, "extra_start": extra_start, "records": records, "bytes_read": bytes_read}


def _read_record(path: Path | str, index: dict[str, Any], rid: int,
                 limit: int | None = None, cancel_event=None) -> bytes | None:
    _check_cancel(cancel_event)
    rec = index["records"].get(rid)
    if not rec or not rec["valid"] or (limit is not None and rec["size"] > limit):
        return None
    with open(path, "rb", buffering=0) as f:
        f.seek(rec["offset"])
        data = f.read(rec["size"])
    return data if len(data) == rec["size"] else None


# ── Metadata record (protobuf ExtraMetadata, field numbers from telemetry-parser) ──

def _varint(buf: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        if pos >= len(buf) or shift > 63:
            raise ValueError("bad varint")
        b = buf[pos]
        pos += 1
        value |= (b & 0x7F) << shift
        if not b & 0x80:
            return value, pos
        shift += 7


def _protobuf_fields(buf: bytes) -> dict[int, list[tuple[int, Any]]]:
    fields: dict[int, list[tuple[int, Any]]] = {}
    pos = 0
    while pos < len(buf):
        key, pos = _varint(buf, pos)
        tag, wire = key >> 3, key & 7
        if wire == 0:
            value, pos = _varint(buf, pos)
        elif wire == 1:
            value, pos = buf[pos:pos + 8], pos + 8
        elif wire == 2:
            length, pos = _varint(buf, pos)
            value, pos = buf[pos:pos + length], pos + length
        elif wire == 5:
            value, pos = buf[pos:pos + 4], pos + 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        if pos > len(buf):
            raise ValueError("truncated protobuf")
        fields.setdefault(tag, []).append((wire, value))
    return fields


def decode_metadata(buf: bytes) -> dict[str, Any]:
    f = _protobuf_fields(buf)

    def last(tag: int, wire: int) -> Any:
        values = [v for w, v in f.get(tag, ()) if w == wire]
        return values[-1] if values else None

    def text(tag: int) -> str:
        v = last(tag, 2)
        return v.decode("utf-8", errors="replace").strip() if v is not None else ""

    def integer(tag: int, signed: bool = True) -> int | None:
        v = last(tag, 0)
        if v is None:
            return None
        return v - (1 << 64) if signed and v >= (1 << 63) else v

    return {
        "camera_type": text(2),
        "fw_version": text(3),
        "creation_time": integer(7, signed=False),
        "total_time": integer(10, signed=False),
        "frame_rate": integer(20),
        "first_frame_timestamp": integer(24),
        "first_gps_timestamp": integer(36),
        "is_raw_gyro": bool(integer(62)),
    }


def read_metadata(path: Path | str, index: dict[str, Any] | None = None,
                  cancel_event=None) -> dict[str, Any] | None:
    index = index or read_trailer_index(path, cancel_event=cancel_event)
    buf = _read_record(path, index, REC_METADATA, limit=MAX_METADATA_RECORD, cancel_event=cancel_event)
    if buf is None:
        return None
    try:
        return decode_metadata(buf)
    except (ValueError, struct.error, IndexError):
        return None


# ── Record decoders (layouts from telemetry-parser src/insta360/record.rs) ──

def _timestamps(raw_ms: np.ndarray, md: dict[str, Any]) -> np.ndarray:
    t = raw_ms - (md.get("first_frame_timestamp") or 0) / 1000.0
    if md.get("is_raw_gyro"):
        t = t / 1000.0
    return t


def regular_clock_mask(t: np.ndarray, max_gap: float, lo: float = -float("inf"),
                       hi: float = float("inf"), min_run: int = 4) -> np.ndarray:
    """Samples that lie on an increasing clock: inside ``[lo, hi]`` and part of a run
    of at least ``min_run`` samples linked by steps in ``(0, max_gap]``.

    A record cut short inside the file still passes the record-header check,
    but then begins with misaligned bytes of the previous record; their
    "timestamps" are random and are dropped here instead of reaching the HUD.
    On intact data nothing is dropped.
    """
    t = np.asarray(t, dtype=np.float64)
    ok = np.isfinite(t) & (t >= lo) & (t <= hi)
    if len(t) < 2:
        return ok
    d = np.diff(t)
    step = ok[:-1] & ok[1:] & (d > 0.0) & (d <= max_gap)
    edges = np.diff(np.r_[0, step.astype(np.int8), 0])
    starts, ends = np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)
    long_runs = (ends - starts + 1) >= max(2, int(min_run))
    mark = np.zeros(len(t) + 1, dtype=np.int64)
    np.add.at(mark, starts[long_runs], 1)
    np.add.at(mark, ends[long_runs] + 1, -1)
    return np.cumsum(mark[:-1]) > 0


def _sorted_unique(rows: np.ndarray) -> np.ndarray:
    if len(rows) > 1 and np.any(np.diff(rows[:, 0]) <= 0.0):
        rows = rows[np.argsort(rows[:, 0], kind="stable")]
        rows = rows[np.r_[True, np.diff(rows[:, 0]) > 0.0]]
    return rows


def decode_exposure(path: Path | str, index: dict[str, Any], md: dict[str, Any] | None,
                    cancel_event=None) -> np.ndarray:
    """``[t_s, shutter_s]`` per sensor frame."""
    if not md:
        return np.empty((0, 2))
    buf = _read_record(path, index, REC_EXPOSURE, cancel_event=cancel_event)
    if not buf:
        return np.empty((0, 2))
    arr = np.frombuffer(buf, dtype=np.dtype([("t", "<u8"), ("v", "<f8")]), count=len(buf) // 16)
    if not len(arr):
        return np.empty((0, 2))
    out = np.column_stack([_timestamps(arr["t"].astype(np.float64) / 1000.0, md),
                           arr["v"].astype(np.float64)])
    keep = regular_clock_mask(out[:, 0], EXPOSURE_MAX_GAP_S, -10.0, MAX_CLIP_S)
    return _sorted_unique(out[keep & np.isfinite(out[:, 1]) & (out[:, 1] > 0) & (out[:, 1] < 60.0)])


def _align_iso_timestamps(
    raw_t: np.ndarray,
    iso: np.ndarray,
    md: dict[str, Any] | None,
    exp: np.ndarray | None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Align AAAData timestamps to the camera clock / Exposure when possible.

    On Insta360 Ace Pro, AAAData ``t`` shares the camera clock with
    ``first_frame_timestamp`` and ``Exposure`` (record 4), but starts ~1 s
    after frame 0 and runs in ~15 Hz 2-sample bursts, sometimes with a
    firmware-dependent residual offset relative to Exposure. When AAAData
    clearly overlaps Exposure on that shared clock, anchor to
    ``first_frame_timestamp`` and refine any residual shift by sparse
    cross-correlation of opposing 15 Hz ISO and Exposure step changes.
    Otherwise fall back to ``(raw_t - raw_t[0]) / 1000.0``.
    """
    t_rel = (raw_t - raw_t[0]) / 1000.0
    if not md or exp is None or not len(exp):
        return t_rel, {"mode": "fallback_relative", "lag_ms": 0.0}

    ff_val = md.get("first_frame_timestamp")
    if ff_val is None:
        return t_rel, {"mode": "fallback_relative", "lag_ms": 0.0}

    ff_ms = (ff_val / 1000.0) if md.get("is_raw_gyro") else float(ff_val)
    t_ff = (raw_t - ff_ms) / 1000.0

    exp_start, exp_end = float(exp[0, 0]), float(exp[-1, 0])
    aaa_start, aaa_end = float(t_ff[0]), float(t_ff[-1])
    same_clock = (
        -5.0 <= aaa_start <= 5.0
        and aaa_start < exp_end
        and aaa_end > exp_start
        and abs(aaa_end - exp_end) <= max(2.0, 0.05 * max(0.0, exp_end))
    )
    if not same_clock:
        return t_rel, {"mode": "fallback_separate_clock", "lag_ms": 0.0}

    dt_ms = np.diff(raw_t)
    is_bursty = len(dt_ms) >= 4 and (
        float(np.median(dt_ms)) < 28.0
        or (float(np.percentile(dt_ms, 25)) < 20.0 and float(np.percentile(dt_ms, 75)) > 45.0)
    )
    if is_bursty:
        g_starts = np.r_[0, np.flatnonzero(dt_ms >= AAA_BURST_GAP_MS) + 1]
        g_ends = np.r_[g_starts[1:] - 1, len(raw_t) - 1]
        t_grp = 0.5 * (t_ff[g_starts] + t_ff[g_ends])
        iso_grp = iso[g_ends]
    else:
        t_grp = t_ff
        iso_grp = iso

    lag_s = 0.0
    mode = "first_frame_timestamp"
    if len(exp) >= 2 and len(iso_grp) >= 2:
        sj = np.flatnonzero(np.abs(np.log2(exp[1:, 1] / exp[:-1, 1])) > AAA_JUMP_THRESHOLD_EV) + 1
        ij = np.flatnonzero(np.abs(np.log2(iso_grp[1:] / np.maximum(iso_grp[:-1], 1.0))) > AAA_JUMP_THRESHOLD_EV) + 1
        if len(sj) >= 3 and len(ij) >= 3:
            te = exp[sj, 0]
            de = np.log2(exp[sj, 1] / exp[sj - 1, 1])
            ti = t_grp[ij]
            di = np.log2(iso_grp[ij] / iso_grp[ij - 1])

            cand_lags = []
            cand_weights = []
            j_lo = np.searchsorted(ti, te - AAA_XCORR_WINDOW_S, side="left")
            j_hi = np.searchsorted(ti, te + AAA_XCORR_WINDOW_S, side="right")
            for idx_e in range(len(te)):
                for idx_i in range(j_lo[idx_e], j_hi[idx_e]):
                    if de[idx_e] * di[idx_i] < 0.0 and abs(de[idx_e] + di[idx_i]) < 0.35:
                        cand_lags.append(te[idx_e] - ti[idx_i])
                        cand_weights.append(min(abs(de[idx_e]), abs(di[idx_i])))

            if len(cand_lags) >= 5:
                lags_arr = np.asarray(cand_lags, dtype=np.float64)
                weights_arr = np.asarray(cand_weights, dtype=np.float64)
                grid = np.arange(-AAA_XCORR_SEARCH_S, AAA_XCORR_SEARCH_S + 0.5 * AAA_XCORR_STEP_S, AAA_XCORR_STEP_S)
                kern = np.maximum(0.0, 1.0 - np.abs(grid[:, None] - lags_arr[None, :]) / AAA_XCORR_HALF_WIDTH_S)
                scores = kern @ weights_arr
                best_idx = int(np.argmax(scores))
                zero_idx = int(np.argmin(np.abs(grid)))
                best_score = float(scores[best_idx])
                zero_score = float(scores[zero_idx])
                if best_score > max(2.0, zero_score * 1.15):
                    lag_s = float(grid[best_idx])
                    mode = "exposure_xcorr_15hz"

    return t_ff + lag_s, {"mode": mode, "lag_ms": lag_s * 1000.0, "is_bursty": bool(is_bursty)}


def decode_iso(
    path: Path | str,
    index: dict[str, Any],
    cancel_event=None,
    md: dict[str, Any] | None = None,
    exp: np.ndarray | None = None,
    alignment_info: dict[str, Any] | None = None,
) -> np.ndarray:
    """``[t_s, iso]`` per AAAData sample.

    When ``md`` and ``exp`` confirm AAAData shares the camera clock with
    ``first_frame_timestamp``, timestamps are anchored to ``first_frame_timestamp``
    and refined against Exposure step changes (accounting for ~15 Hz 3A bursts).
    Otherwise falls back to relative time from entry 0.
    """
    buf = _read_record(path, index, REC_AAA, cancel_event=cancel_event)
    if not buf:
        return np.empty((0, 2))
    arr = np.frombuffer(buf, dtype=np.dtype([("t", "<u4"), ("ev", "<f4"), ("exp", "<f4"), ("stat", "<u4"),
                                             ("luma", "<u4"), ("tmp", "<u4", (7,))]), count=len(buf) // 48)
    if not len(arr):
        return np.empty((0, 2))
    raw_t = arr["t"].astype(np.float64)
    keep = regular_clock_mask(raw_t, AAA_MAX_GAP_MS)
    if not keep.any():
        return np.empty((0, 2))
    luma = arr["luma"].astype(np.int64)
    iso = ((100 * ((luma & 0xFFF80000) >> 19)) >> 6).astype(np.float64)
    valid = keep & (iso > 0)
    if not valid.any():
        return np.empty((0, 2))
    t, info = _align_iso_timestamps(raw_t[valid], iso[valid], md, exp)
    if alignment_info is not None:
        alignment_info.update(info)
    out = np.column_stack([t, iso[valid]])
    return _sorted_unique(out)


# ── Start datetime resolution (local vs UTC / DST, no double offset) ──────

def _read_mp4_mvhd_creation_time(path: Path | str) -> datetime | None:
    """Read MP4 mvhd creation_time (UTC 1904 epoch -> local) stopping cleanly before trailer."""
    try:
        size = os.path.getsize(path)
        with open(path, "rb", buffering=0) as f:
            offset = 0
            while offset + 8 <= size:
                f.seek(offset)
                raw = f.read(8)
                if len(raw) != 8:
                    return None
                bsize, tag = struct.unpack(">I4s", raw)
                hdr = 8
                if bsize == 1:
                    ext = f.read(8)
                    if len(ext) != 8:
                        return None
                    bsize = struct.unpack(">Q", ext)[0]
                    hdr = 16
                elif bsize == 0:
                    bsize = size - offset
                if bsize < hdr or offset + bsize > size:
                    return None
                if tag == b"moov":
                    if bsize - hdr > 64 * 1024 * 1024:
                        return None
                    moov = f.read(bsize - hdr)
                    top = children(moov)
                    if b"mvhd" in top:
                        dt, _, _ = clock_header(top[b"mvhd"])
                        return dt
                    return None
                offset += bsize
    except (OSError, TelemetryError, struct.error, ValueError):
        return None
    return None


def _resolve_start_datetime(path: Path | str, md: dict[str, Any] | None) -> datetime | None:
    """Resolve recording start as timezone-aware local datetime without double offset.

    Insta360 ExtraMetadata field 7 (creation_time) stores local wall-clock time as
    an integer YYYYMMDDHHMMSS (e.g. 20261204154427). Interpreting it directly as
    local time via ``datetime(...).astimezone()`` preserves DST rules for that date
    and avoids shifting an already-local timestamp by UTC offset a second time.
    """
    if md:
        ct = md.get("creation_time")
        if isinstance(ct, int) and 19700101000000 <= ct <= 29991231235959:
            try:
                year, rem = divmod(ct, 10_000_000_000)
                month, rem = divmod(rem, 100_000_000)
                day, rem = divmod(rem, 1_000_000)
                hour, rem = divmod(rem, 10_000)
                minute, second = divmod(rem, 100)
                return datetime(year, month, day, hour, minute, second).astimezone()
            except (OverflowError, OSError, ValueError):
                pass
        elif isinstance(ct, int) and 946684800 <= ct < 4102444800:
            try:
                return datetime.fromtimestamp(ct, tz=timezone.utc).astimezone()
            except (OverflowError, OSError, ValueError):
                pass

        gps_ms = md.get("first_gps_timestamp")
        if isinstance(gps_ms, int) and 946684800_000 <= gps_ms < 4102444800_000:
            try:
                return datetime.fromtimestamp(gps_ms / 1000.0, tz=timezone.utc).astimezone()
            except (OverflowError, OSError, ValueError):
                pass

    return _read_mp4_mvhd_creation_time(path)


def _nearest_indices(src_t: np.ndarray, query_t: np.ndarray) -> np.ndarray:
    if not len(src_t) or not len(query_t):
        return np.empty(0, dtype=np.intp)
    idx_r = np.searchsorted(src_t, query_t, side="left")
    idx_r = np.clip(idx_r, 0, len(src_t) - 1)
    idx_l = np.maximum(idx_r - 1, 0)
    use_l = (idx_r > 0) & ((query_t - src_t[idx_l]) <= (src_t[idx_r] - query_t))
    return np.where(use_l, idx_l, idx_r)


# ── SportCamComparator provider ────────────────────────────────────────────

class Insta360Telemetry:
    """Native, seek-based Insta360 trailer telemetry provider."""

    generate_ass = GPMFTelemetry.generate_ass
    _fmt_ass_time = staticmethod(GPMFTelemetry._fmt_ass_time)

    def __init__(self, filename: Path | str, cancel_event=None):
        started = time.perf_counter()
        self.filename = str(filename)
        self.camera_name = "Insta360"
        self.firmware = ""
        self.verified_model = False
        self.samples: list[TelemetrySample] = []
        self.timestamps: list[float] = []
        self._base_dt: datetime | None = None

        _check_cancel(cancel_event)
        t0 = time.perf_counter()
        index = read_trailer_index(self.filename, cancel_event=cancel_event)
        index_seconds = time.perf_counter() - t0

        t1 = time.perf_counter()
        md = read_metadata(self.filename, index, cancel_event=cancel_event)
        meta_seconds = time.perf_counter() - t1

        if md:
            if md.get("camera_type"):
                self.camera_name = md["camera_type"]
            self.firmware = md.get("fw_version") or ""
            self.verified_model = self.camera_name in VERIFIED_MODELS
        self._base_dt = _resolve_start_datetime(self.filename, md)

        t2 = time.perf_counter()
        iso_alignment: dict[str, Any] = {}
        exp = decode_exposure(self.filename, index, md, cancel_event=cancel_event)
        iso = decode_iso(
            self.filename, index, cancel_event=cancel_event,
            md=md, exp=exp, alignment_info=iso_alignment,
        )
        decode_seconds = time.perf_counter() - t2

        _check_cancel(cancel_event)
        t3 = time.perf_counter()
        self.samples = self._build_samples(iso, exp, cancel_event=cancel_event)
        self.timestamps = [s.timestamp for s in self.samples]
        merge_seconds = time.perf_counter() - t3

        bytes_read = index.get("bytes_read", 0)
        for rid in (REC_METADATA, REC_EXPOSURE, REC_AAA):
            rec = index["records"].get(rid)
            if rec and rec["valid"]:
                bytes_read += rec["size"]

        self.benchmark = {
            "file_size": index["file_size"],
            "trailer_size": index["extra_size"],
            "trailer_version": index["version"],
            "index_seconds": index_seconds,
            "metadata_seconds": meta_seconds,
            "decode_seconds": decode_seconds,
            "merge_seconds": merge_seconds,
            "provider_seconds": time.perf_counter() - started,
            "bytes_read": bytes_read,
            "iso_samples": int(len(iso)),
            "exposure_samples": int(len(exp)),
            "merged_samples": len(self.samples),
            "iso_alignment": iso_alignment,
        }
        if self.timestamps:
            print(
                f"Insta360 native: model={self.camera_name}, fw={self.firmware or '-'}, "
                f"iso={len(iso)}, exp={len(exp)}, samples={len(self.samples)}, "
                f"time={self.timestamps[0]:.3f}..{self.timestamps[-1]:.3f}s, "
                f"provider={self.benchmark['provider_seconds']:.4f}s"
            )
        else:
            print(f"Insta360 native: model={self.camera_name}, brak poprawnych próbek ISO/EXP")

    def _build_samples(self, iso: np.ndarray, exp: np.ndarray, cancel_event=None) -> list[TelemetrySample]:
        has_iso = len(iso) > 0
        has_exp = len(exp) > 0
        if not has_iso and not has_exp:
            return []

        parts = []
        if has_iso:
            t_iso = iso[:, 0]
            parts.append(t_iso[t_iso >= 0.0])
        else:
            t_iso = np.empty(0, dtype=np.float64)

        if has_exp:
            t_exp = exp[:, 0]
            pos_exp = t_exp[t_exp >= 0.0]
            if len(pos_exp):
                parts.append(pos_exp)
            elif not has_iso:
                # Exposure only exists before t=0 (e.g. tiny clip): anchor at t=0.0
                parts.append(np.array([0.0], dtype=np.float64))
        else:
            t_exp = np.empty(0, dtype=np.float64)

        times = np.unique(np.concatenate(parts)) if parts else np.empty(0, dtype=np.float64)
        if not len(times):
            return []

        if has_iso:
            i_idx = _nearest_indices(t_iso, times)
            iso_arr = np.rint(iso[i_idx, 1]).astype(np.int64)
            # Do not fabricate ISO for initial frames before AAAData begins.
            missing_lead = times < (t_iso[0] - AAA_LEAD_TOLERANCE_S)
            if missing_lead.any():
                iso_vals: list[int | None] = [
                    None if missing else int(val)
                    for missing, val in zip(missing_lead.tolist(), iso_arr.tolist())
                ]
            else:
                iso_vals = iso_arr.tolist()
        else:
            iso_vals = [None] * len(times)

        if has_exp:
            e_idx = _nearest_indices(t_exp, times)
            exp_vals: list[float | None] = exp[e_idx, 1].tolist()
        else:
            exp_vals = [None] * len(times)

        times_list = times.tolist()
        base_dt = self._base_dt
        if base_dt is not None:
            samples = []
            for idx, (t, iv, ev) in enumerate(zip(times_list, iso_vals, exp_vals)):
                if cancel_event is not None and (idx & 0x3FFF) == 0 and cancel_event.is_set():
                    raise TelemetryError("Anulowano odczyt telemetrii Insta360.")
                samples.append(TelemetrySample(t, iv, ev, base_dt + timedelta(seconds=t)))
            return samples

        _check_cancel(cancel_event)
        return [TelemetrySample(t, iv, ev, None) for t, iv, ev in zip(times_list, iso_vals, exp_vals)]

    def get_at(self, sec: float) -> TelemetrySample:
        if not self.samples:
            return TelemetrySample(sec)
        index = bisect_left(self.timestamps, sec)
        if index == len(self.samples):
            index -= 1
        elif index and sec - self.timestamps[index - 1] <= self.timestamps[index] - sec:
            index -= 1
        return self.samples[index]

    def get_datetime_at(self, sec: float) -> datetime | None:
        return self._base_dt + timedelta(seconds=sec) if self._base_dt else None

    def get_overlay_text(self, sec: float) -> str:
        sample = self.get_at(sec)
        if not self.samples or (sample.iso is None and sample.exposure is None):
            return "Brak danych telemetrii"
        lines = [self.camera_name] if self.camera_name else []
        if sample.dt is not None:
            lines.append(sample.dt.strftime("%Y-%m-%d  %H:%M:%S"))
        lines.append(f"TIME : {sec:.3f}s")
        iso_str = str(sample.iso) if sample.iso is not None else "N/A"
        lines.append(f"ISO  : {iso_str}")
        exp_str = (
            f"1/{max(1, round(1.0 / sample.exposure))}"
            if sample.exposure is not None and sample.exposure > 0
            else "N/A"
        )
        lines.append(f"EXP  : {exp_str}")
        return "\n".join(lines)
