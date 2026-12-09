"""Regression tests for AMD Legacy capability detection, HDR->SDR, cache, and version."""
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

import app_version
import backend_benchmark
import export_prepare
import video_encoder
from telemetry_dji import DJITelemetry
from telemetry_gpmf import GPMFTelemetry, TelemetrySample


class _DummyProvider:
    def __init__(self, filename: str):
        self.filename = filename
        self.camera_name = "TestCam"
        self.samples = []

    def get_datetime_at(self, _sec):
        return None

    def generate_ass(self, *_args, **_kwargs):
        return ""


def test_app_version_single_source():
    assert app_version.APP_VERSION == "1.1.0"
    assert app_version.APP_FILE_VERSION == "1.1.0.0"


def test_iso_na_uniformity_across_providers():
    gpmf = GPMFTelemetry.__new__(GPMFTelemetry)
    gpmf.camera_name = "GoPro"
    gpmf.samples = [TelemetrySample(timestamp=0.0, iso=None, exposure=0.01)]
    gpmf.timestamps = [0.0]
    gpmf_text = gpmf.get_overlay_text(0.0)
    assert "ISO  : N/A" in gpmf_text
    assert "None" not in gpmf_text

    dji = DJITelemetry.__new__(DJITelemetry)
    dji.camera_name = "DJI"
    dji.samples = [TelemetrySample(timestamp=0.0, iso=None, exposure=0.01)]
    dji.timestamps = [0.0]
    dji_text = dji.get_overlay_text(0.0)
    assert "ISO  : N/A" in dji_text
    assert "EXP  : 1/100" in dji_text
    assert "None" not in dji_text


def test_capability_cache_prevents_repeated_failed_8k_probes(tmp_path, monkeypatch):
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffmpeg.write_bytes(b"MZ_TEST")
    cache_file = tmp_path / "cap_cache.json"

    monkeypatch.setattr(video_encoder, "_get_capability_cache_file", lambda: cache_file)
    monkeypatch.setattr(video_encoder, "_DISK_CACHE_LOADED", False)
    monkeypatch.setattr(video_encoder, "_DISK_CACHE_DATA", {})
    monkeypatch.setattr(video_encoder, "_CAPABILITY_CACHE", {})
    monkeypatch.setattr(video_encoder, "_FFMPEG_VERSION_CACHE", {})
    monkeypatch.setattr(video_encoder, "_GPU_ENV_FINGERPRINT", "AMD Radeon (TM) Graphics|31.0.21925.1001")
    monkeypatch.setattr(video_encoder, "_AMF_RUNTIME_FINGERPRINT", "amfrt64.dll=1.4.30")
    monkeypatch.setattr(video_encoder, "_is_mocked_subprocess", lambda: False)

    calls = []

    def fake_run(cmd, **_kwargs):
        calls.append(cmd)
        if "-version" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "ffmpeg version 9.0.1-test", "")
        return subprocess.CompletedProcess(cmd, 1, "", "encoder->Init() failed with error 5")

    monkeypatch.setattr(video_encoder.subprocess, "run", fake_run)

    ok1, _ = video_encoder.probe_encoder_capability(
        "hevc_amf", 3840, 4320, str(fake_ffmpeg), preset="quality", profile="main"
    )
    assert ok1 is False
    encode_calls_after_first = [c for c in calls if "-version" not in c]
    assert len(encode_calls_after_first) == 1

    # Second call for 3840x4320 hits cache; 7680x4320 also skips probing because 3840x4320 failed!
    ok2, _ = video_encoder.probe_encoder_capability(
        "hevc_amf", 3840, 4320, str(fake_ffmpeg), preset="quality", profile="main"
    )
    ok3, _ = video_encoder.probe_encoder_capability(
        "hevc_amf", 7680, 4320, str(fake_ffmpeg), preset="quality", profile="main"
    )
    assert ok2 is False and ok3 is False
    assert len([c for c in calls if "-version" not in c]) == 1

    # Changing driver or preset invalidates fingerprint and probes again
    monkeypatch.setattr(video_encoder, "_GPU_ENV_FINGERPRINT", "AMD Radeon (TM) Graphics|32.0.100.1")
    ok4, _ = video_encoder.probe_encoder_capability(
        "hevc_amf", 3840, 4320, str(fake_ffmpeg), preset="quality", profile="main"
    )
    assert ok4 is False
    assert len([c for c in calls if "-version" not in c]) == 2


def test_amd_legacy_hdr_mixed_8bit_only_never_sends_10bit_and_notifies_user(tmp_path, monkeypatch):
    v1 = tmp_path / "gopro_hlg.mp4"
    v2 = tmp_path / "insta_sdr.mp4"
    v1.write_bytes(b"0")
    v2.write_bytes(b"0")
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffmpeg.write_bytes(b"MZ")

    ffprobe_map = {
        str(v1): {
            "format": {"duration": "12.0"},
            "streams": [{
                "codec_type": "video", "width": 3840, "height": 2160, "avg_frame_rate": "30000/1001",
                "pix_fmt": "yuv420p10le", "color_space": "bt2020nc", "color_transfer": "arib-std-b67",
                "color_primaries": "bt2020", "color_range": "pc",
                "side_data_list": [{
                    "side_data_type": "Display Matrix",
                    "displaymatrix": "\n00000000: -65536 0 0\n00000001: 0 -65536 0",
                    "rotation": -180,
                }],
            }],
        },
        str(v2): {
            "format": {"duration": "12.0"},
            "streams": [{
                "codec_type": "video", "width": 3840, "height": 2160, "avg_frame_rate": "30000/1001",
                "pix_fmt": "yuvj420p", "color_space": "bt709", "color_transfer": "bt709",
                "color_primaries": "bt709", "color_range": "pc",
                "side_data_list": [{
                    "side_data_type": "Display Matrix",
                    "displaymatrix": "\n00000000: -65536 0 0\n00000001: 0 -65536 0",
                    "rotation": -180,
                }],
            }],
        },
    }

    monkeypatch.setattr(export_prepare, "resolve_legacy_ffprobe", lambda _hw: "ffprobe")
    monkeypatch.setattr(export_prepare, "resolve_legacy_ffmpeg", lambda _hw: str(fake_ffmpeg))
    monkeypatch.setattr(export_prepare, "probe_legacy_encoder", lambda enc, *_a: enc == "hevc_amf")
    monkeypatch.setattr(export_prepare, "probe_encoder_limit", lambda *_a: (3840, 2160))
    monkeypatch.setattr(video_encoder, "_is_mocked_subprocess", lambda: False)
    monkeypatch.setattr(
        export_prepare.subprocess,
        "run",
        lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, json.dumps(ffprobe_map[cmd[-1]]), ""),
    )

    def fake_cap(enc, w, h, _exe, *, preset="balanced", profile="main", **_k):
        if profile == "main10":
            return False, "10-bit encoder is not supported by AMD GPU drivers versions lower than 23.30."
        return True, "PASS"

    monkeypatch.setattr(video_encoder, "probe_encoder_capability", fake_cap)

    opts = {
        "hw": "AMD AMF",
        "backend": 2,
        "preset": "Najlepsza jakość",
        "playback_speed": 1,
        "dual_4k": False,
        "pad_to_16_9": True,
        "layout": "top_bottom",
        "offset": 0,
        "bitrate": 50.0,
        "audio": "mute",
        "overlay": True,
        "export_preview": True,
        "preview_port": 55555,
        "output": str(tmp_path / "out.mp4"),
    }
    mode, _exe, args, _dur, backend = export_prepare.prepare_export(
        opts, (_DummyProvider(str(v1)), _DummyProvider(str(v2))), tmp_path
    )
    assert mode == "legacy"
    assert backend == "AMD_AMF_LEGACY"
    assert args[args.index("-profile:v") + 1] == "main"
    assert args[args.index("-quality") + 1] == "quality"
    assert "-display_rotation:v:0" in args
    fc = args[args.index("-filter_complex") + 1]
    assert "tonemap=tonemap=hable" in fc
    assert "format=nv12[v]" in fc
    assert any("HDR/HLG" in msg for msg in opts.get("_export_notices", []))


def test_amd_legacy_does_not_restrict_10bit_when_driver_supports_main10(tmp_path, monkeypatch):
    v1 = tmp_path / "hlg1.mp4"
    v2 = tmp_path / "hlg2.mp4"
    v1.write_bytes(b"0")
    v2.write_bytes(b"0")
    fake_ffmpeg = tmp_path / "ffmpeg.exe"
    fake_ffmpeg.write_bytes(b"MZ")

    hlg_payload = {
        "format": {"duration": "5.0"},
        "streams": [{
            "codec_type": "video", "width": 3840, "height": 2160, "avg_frame_rate": "30/1",
            "pix_fmt": "yuv420p10le", "color_space": "bt2020nc", "color_transfer": "arib-std-b67",
            "color_primaries": "bt2020", "color_range": "tv",
        }],
    }
    monkeypatch.setattr(export_prepare, "resolve_legacy_ffprobe", lambda _hw: "ffprobe")
    monkeypatch.setattr(export_prepare, "resolve_legacy_ffmpeg", lambda _hw: str(fake_ffmpeg))
    monkeypatch.setattr(export_prepare, "probe_legacy_encoder", lambda enc, *_a: enc == "hevc_amf")
    monkeypatch.setattr(export_prepare, "probe_encoder_limit", lambda *_a: (3840, 2160))
    monkeypatch.setattr(video_encoder, "_is_mocked_subprocess", lambda: False)
    monkeypatch.setattr(
        export_prepare.subprocess,
        "run",
        lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, json.dumps(hlg_payload), ""),
    )
    monkeypatch.setattr(video_encoder, "probe_encoder_capability", lambda *_a, **_k: (True, "PASS"))

    opts = {
        "hw": "AMD AMF",
        "backend": 2,
        "preset": "balanced",
        "playback_speed": 1,
        "dual_4k": False,
        "pad_to_16_9": True,
        "layout": "left_right",
        "offset": 0,
        "bitrate": 30.0,
        "audio": "mute",
        "overlay": False,
        "export_preview": False,
        "output": str(tmp_path / "out_hdr.mp4"),
    }
    _mode, _exe, args, _dur, _backend = export_prepare.prepare_export(
        opts, (_DummyProvider(str(v1)), _DummyProvider(str(v2))), tmp_path
    )
    assert args[args.index("-profile:v") + 1] == "main10"
    assert args[args.index("-bitdepth") + 1] == "10"
    fc = args[args.index("-filter_complex") + 1]
    assert "format=p010le[v]" in fc
    assert opts.get("_export_notices", []) == []


def test_backend_selector_blocks_silent_cpu_fallback(monkeypatch):
    monkeypatch.setattr(video_encoder, "probe_gpu_exporter", lambda *_a, **_k: (False, "fail", {}))
    monkeypatch.setattr(video_encoder, "probe_legacy_encoder", lambda *_a, **_k: False)
    with pytest.raises(RuntimeError, match="CPU"):
        backend_benchmark.BackendSelector.select_backend("AMD AMF", 3840, 2160)
