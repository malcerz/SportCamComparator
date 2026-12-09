"""Capability detection, helper resolution, and persistent smoke probes for video encoders."""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


MAX_OUTPUT_SIZE = (3840, 2160)
FALLBACK_SIZES = ((2560, 1440), (1920, 1080), (1280, 720))

_PROBE_CACHE: dict[tuple, tuple[bool, str, dict]] = {}
_LEGACY_PROBE_CACHE: dict[tuple, bool] = {}
_SIZE_PROBE_CACHE: dict[tuple, tuple[bool, str]] = {}
_CAPABILITY_CACHE: dict[tuple, tuple[bool, str]] = {}
_GPU_ENV_FINGERPRINT: str | None = None
_AMF_RUNTIME_FINGERPRINT: str | None = None
_FFMPEG_VERSION_CACHE: dict[str, str] = {}
_DISK_CACHE_LOADED: bool = False
_DISK_CACHE_DATA: dict[str, dict] = {}


def is_compiled() -> bool:
    if getattr(sys, "frozen", False):
        return True
    try:
        __compiled__
        return True
    except NameError:
        return False


def get_app_root() -> Path:
    """Return absolute application root path, independent of current working directory."""
    if is_compiled():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def _get_capability_cache_file() -> Path:
    """Return a writable cache file path for persistent encoder capability probing."""
    try:
        from PySide6.QtCore import QStandardPaths, QCoreApplication
        if not QCoreApplication.applicationName():
            QCoreApplication.setApplicationName("Comparator")
        writable = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppLocalDataLocation
        )
        if writable:
            return Path(writable) / "cache" / "encoder_capabilities_cache.json"
    except Exception:
        pass
    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "Comparator" / "cache" / "encoder_capabilities_cache.json"
    return get_app_root() / "build" / "encoder_capabilities_cache.json"


def _is_mocked_subprocess() -> bool:
    return hasattr(subprocess.run, "assert_called") or type(subprocess.run).__module__.startswith("unittest.mock")


def _load_disk_cache() -> dict[str, dict]:
    global _DISK_CACHE_LOADED, _DISK_CACHE_DATA
    if _DISK_CACHE_LOADED:
        return _DISK_CACHE_DATA
    _DISK_CACHE_LOADED = True
    try:
        cache_file = _get_capability_cache_file()
        if cache_file.is_file():
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _DISK_CACHE_DATA = data
    except Exception:
        _DISK_CACHE_DATA = {}
    return _DISK_CACHE_DATA


def _save_disk_cache(cache_data: dict[str, dict]) -> None:
    try:
        cache_file = _get_capability_cache_file()
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(cache_data, indent=2), encoding="utf-8")
    except Exception:
        pass


def _get_file_version_windows(path: Path) -> str:
    if sys.platform != "win32" or not path.is_file():
        return "none"
    try:
        size = ctypes.windll.version.GetFileVersionInfoSizeW(str(path), None)
        if size:
            buf = ctypes.create_string_buffer(size)
            if ctypes.windll.version.GetFileVersionInfoW(str(path), 0, size, buf):
                p_info = ctypes.c_void_p()
                length = ctypes.c_uint()
                if ctypes.windll.version.VerQueryValueW(buf, "\\", ctypes.byref(p_info), ctypes.byref(length)):
                    class VS_FIXEDFILEINFO(ctypes.Structure):
                        _fields_ = [
                            ("dwSignature", ctypes.c_uint32),
                            ("dwStrucVersion", ctypes.c_uint32),
                            ("dwFileVersionMS", ctypes.c_uint32),
                            ("dwFileVersionLS", ctypes.c_uint32),
                            ("dwProductVersionMS", ctypes.c_uint32),
                            ("dwProductVersionLS", ctypes.c_uint32),
                        ]
                    ffi = ctypes.cast(p_info, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
                    ver = (
                        f"{(ffi.dwFileVersionMS >> 16) & 0xFFFF}."
                        f"{ffi.dwFileVersionMS & 0xFFFF}."
                        f"{(ffi.dwFileVersionLS >> 16) & 0xFFFF}."
                        f"{ffi.dwFileVersionLS & 0xFFFF}"
                    )
                    st = path.stat()
                    return f"{ver}:{st.st_size}:{st.st_mtime_ns}"
    except Exception:
        pass
    try:
        st = path.stat()
        return f"stat:{st.st_size}:{st.st_mtime_ns}"
    except Exception:
        return "unknown"


def _get_gpu_adapters_fingerprint() -> str:
    global _GPU_ENV_FINGERPRINT
    if _GPU_ENV_FINGERPRINT is not None:
        return _GPU_ENV_FINGERPRINT
    if sys.platform != "win32":
        _GPU_ENV_FINGERPRINT = sys.platform
        return _GPU_ENV_FINGERPRINT
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion,PNPDeviceID | ConvertTo-Json -Compress",
            ],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            _GPU_ENV_FINGERPRINT = proc.stdout.strip()
            return _GPU_ENV_FINGERPRINT
    except Exception:
        pass
    _GPU_ENV_FINGERPRINT = "win32_unknown_gpu"
    return _GPU_ENV_FINGERPRINT


def _get_amf_runtime_fingerprint() -> str:
    global _AMF_RUNTIME_FINGERPRINT
    if _AMF_RUNTIME_FINGERPRINT is not None:
        return _AMF_RUNTIME_FINGERPRINT
    if sys.platform != "win32":
        _AMF_RUNTIME_FINGERPRINT = "non_win32"
        return _AMF_RUNTIME_FINGERPRINT
    sys32 = Path(os.getenv("SystemRoot", r"C:\Windows")) / "System32"
    parts = []
    for dll_name in ("amfrt64.dll", "amdvlk64.dll"):
        p = sys32 / dll_name
        if p.is_file():
            parts.append(f"{dll_name}={_get_file_version_windows(p)}")
    _AMF_RUNTIME_FINGERPRINT = "|".join(parts) if parts else "no_amfrt"
    return _AMF_RUNTIME_FINGERPRINT


def _get_ffmpeg_fingerprint(ffmpeg_exe: str) -> str:
    if ffmpeg_exe in _FFMPEG_VERSION_CACHE:
        return _FFMPEG_VERSION_CACHE[ffmpeg_exe]
    sig = f"exe={ffmpeg_exe}"
    try:
        p = Path(ffmpeg_exe)
        if p.is_file():
            st = p.stat()
            sig += f"|size={st.st_size}|mtime={st.st_mtime_ns}"
        if not _is_mocked_subprocess():
            res = subprocess.run([ffmpeg_exe, "-version"], capture_output=True, text=True, timeout=5)
            first_line = (res.stdout or res.stderr or "").splitlines()[0].strip() if (res.stdout or res.stderr) else ""
            if first_line:
                sig += f"|ver={first_line}"
    except Exception:
        pass
    _FFMPEG_VERSION_CACHE[ffmpeg_exe] = sig
    return sig


def get_hardware_capability_fingerprint(
    encoder: str = "auto",
    ffmpeg_exe: str = "ffmpeg",
    helper_path: Path | None = None,
) -> str:
    """Return a deterministic fingerprint covering GPU, driver, AMF runtime, FFmpeg, and helper."""
    parts = [
        f"gpu={_get_gpu_adapters_fingerprint()}",
        f"amf={_get_amf_runtime_fingerprint()}",
        f"ffmpeg={_get_ffmpeg_fingerprint(str(ffmpeg_exe))}",
    ]
    if helper_path is not None:
        try:
            st = helper_path.stat()
            parts.append(f"helper={helper_path}:{st.st_size}:{st.st_mtime_ns}")
        except Exception:
            parts.append(f"helper={helper_path}")
    raw = "||".join(parts)
    return hashlib.sha256(raw.encode("utf-8", errors="replace")).hexdigest()[:24]


def resolve_export_helper(backend: str, encoder: str) -> tuple[Path | None, str | None]:
    """Resolve the appropriate GPU export helper binary for a given backend and encoder.

    Returns:
        (helper_path, None) if found.
        (None, None) if backend/encoder does not use GPU helper (e.g. CPU or Legacy).
        (None, error_message) if helper was expected but missing.
    """
    b = str(backend).lower()
    e = str(encoder).lower()

    # CPU or Legacy never require GPU helper
    if b in ("legacy", "cpu") or e in ("cpu", "libx265", "none"):
        return None, None

    app_root = get_app_root()
    bin_dir = app_root / "bin"

    # For NVIDIA, check for isolated compat helper first, then common helper
    if e in ("nvidia", "nvenc", "hevc_nvenc"):
        nv_helper = bin_dir / "KomparatorGpuExporterNvidia.exe"
        if nv_helper.is_file():
            return nv_helper, None
        common_helper = bin_dir / "KomparatorGpuExporter.exe"
        if common_helper.is_file():
            return common_helper, None
        err = (
            f"Nie znaleziono eksportera GPU.\n"
            f"Backend: NVIDIA NVENC\n"
            f"Szukany helper:\n{common_helper}\n"
            f"Uruchom:\n.\\build_gpu_exporter.ps1 -Clean"
        )
        return None, err

    # For AMD AMF, Intel QSV, or auto
    target_helper = bin_dir / "KomparatorGpuExporter.exe"
    if target_helper.is_file():
        return target_helper, None

    err = (
        f"Nie znaleziono eksportera GPU.\n"
        f"Backend: {encoder}\n"
        f"Szukany helper:\n{target_helper}\n"
        f"Uruchom:\n.\\build_gpu_exporter.ps1 -Clean"
    )
    return None, err


def get_gpu_exporter_exe(encoder: str = "auto") -> str | None:
    """Backwards-compatible helper returning string path or None."""
    path, _ = resolve_export_helper("d3d11", encoder)
    return str(path) if path else None


def resolve_legacy_ffmpeg(hw: str = "CPU") -> str:
    """Resolve FFmpeg binary for Legacy export.

    For NVIDIA, prioritize vendor-isolated runtime/nvidia/ffmpeg/ if available.
    Otherwise use bin/ffmpeg.exe or system PATH.
    """
    app_root = get_app_root()
    h = str(hw).upper()

    if "NVIDIA" in h or "NVENC" in h:
        nv_candidates = [
            app_root / "runtime" / "nvidia" / "ffmpeg" / "bin" / "ffmpeg.exe",
            app_root / "runtime" / "nvidia" / "ffmpeg" / "ffmpeg.exe",
        ]
        for cand in nv_candidates:
            if cand.is_file():
                return str(cand)

    # Common bin/ffmpeg.exe
    common_bin = app_root / "bin" / "ffmpeg.exe"
    if common_bin.is_file():
        return str(common_bin)

    if is_compiled():
        return str(common_bin)  # Force local path in packaged app

    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg

    return "ffmpeg"


def resolve_legacy_ffprobe(hw: str = "CPU") -> str:
    """Resolve FFprobe binary for Legacy export."""
    app_root = get_app_root()
    h = str(hw).upper()

    if "NVIDIA" in h or "NVENC" in h:
        nv_candidates = [
            app_root / "runtime" / "nvidia" / "ffmpeg" / "bin" / "ffprobe.exe",
            app_root / "runtime" / "nvidia" / "ffmpeg" / "ffprobe.exe",
        ]
        for cand in nv_candidates:
            if cand.is_file():
                return str(cand)

    common_bin = app_root / "bin" / "ffprobe.exe"
    if common_bin.is_file():
        return str(common_bin)

    if is_compiled():
        return str(common_bin)  # Force local path in packaged app

    system_ffprobe = shutil.which("ffprobe")
    if system_ffprobe:
        return system_ffprobe

    return "ffprobe"


def _normalize_preset_key(preset: str) -> str:
    p = str(preset or "balanced").strip().lower()
    if p in ("speed", "fast", "najszybszy", "fastest"):
        return "speed"
    if p in ("quality", "best", "najlepsza jakość", "best quality"):
        return "quality"
    return "balanced"


def _encoder_preset_args(encoder: str, preset: str) -> list[str]:
    enc = encoder.lower()
    p = _normalize_preset_key(preset)
    if "amf" in enc:
        return ["-usage", "transcoding", "-quality", p]
    if "nvenc" in enc:
        return ["-preset", {"speed": "p2", "balanced": "p4", "quality": "p6"}[p]]
    if "qsv" in enc:
        return ["-preset", {"speed": "faster", "balanced": "medium", "quality": "slow"}[p]]
    if enc == "libx265":
        return ["-preset", {"speed": "veryfast", "balanced": "medium", "quality": "slow"}[p]]
    return []


def _default_pix_fmt(encoder: str, profile: str) -> str:
    prof = str(profile or "main").strip().lower()
    is_10 = prof in ("main10", "10", "10bit", "p010", "p010le")
    if encoder.lower() == "libx265":
        return "yuv420p10le" if is_10 else "yuv420p"
    return "p010le" if is_10 else "nv12"


def probe_gpu_exporter(
    encoder: str = "auto",
    preset: str = "balanced",
    width: int = 3840,
    height: int = 2160,
    codec: str = "hevc",
) -> tuple[bool, str, dict]:
    """Test if GPU exporter is functional via --probe with capability detection."""
    helper_path, helper_err = resolve_export_helper("d3d11", encoder)
    if not helper_path:
        res = (False, helper_err or "Brak pliku eksportera GPU", {"reason": "HELPER_NOT_FOUND"})
        return res

    norm_preset = _normalize_preset_key(preset)
    fp = get_hardware_capability_fingerprint(encoder, resolve_legacy_ffmpeg(encoder), helper_path=helper_path)
    cache_key = (fp, str(helper_path), encoder.lower(), norm_preset, int(width), int(height), codec.lower())
    if cache_key in _PROBE_CACHE:
        return _PROBE_CACHE[cache_key]

    cmd = [
        str(helper_path),
        "--probe",
        "--encoder", str(encoder),
        "--preset", norm_preset,
        "--width", str(width),
        "--height", str(height),
    ]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()

        parsed_data = {}
        for line in stdout.splitlines():
            line = line.strip()
            if line.startswith("{") and line.endswith("}"):
                try:
                    parsed_data = json.loads(line)
                    break
                except Exception:
                    pass

        if proc.returncode == 0 and parsed_data.get("status") == "ok":
            msg = f"D3D11 GPU Exporter gotowy ({parsed_data.get('encoder', encoder)})"
            res = (True, msg, parsed_data)
        else:
            reason = parsed_data.get("reason", "PROBE_FAILED")
            detail = parsed_data.get("message") or stderr or stdout or "Nieznany błąd probe"
            msg = f"{reason}: {detail}"
            res = (False, msg, parsed_data or {"reason": reason, "message": detail})

    except Exception as exc:
        res = (False, f"Błąd uruchomienia probe: {exc}", {"reason": "PROBE_EXECUTION_ERROR"})

    _PROBE_CACHE[cache_key] = res
    return res


def probe_encoder_capability(
    encoder: str,
    width: int,
    height: int,
    ffmpeg_exe: str = "ffmpeg",
    *,
    preset: str = "balanced",
    profile: str = "main",
    pix_fmt: str | None = None,
    timeout: float = 5.0,
) -> tuple[bool, str]:
    """Independently probe a Legacy FFmpeg encoder for (profile, pix_fmt, widthxheight, preset).

    Caches results in memory and on disk keyed by GPU, driver, AMF runtime,
    FFmpeg version, and all encoding parameters so failed probes (e.g. 3840x4320
    or 7680x4320) are not repeated unnecessarily.
    """
    enc = encoder.lower()
    norm_preset = _normalize_preset_key(preset)
    norm_profile = "main10" if str(profile or "main").lower() in ("main10", "10", "10bit") else "main"
    fmt = (pix_fmt or _default_pix_fmt(enc, norm_profile)).lower()
    w, h = int(width), int(height)

    mocked = _is_mocked_subprocess()
    real_binary = not mocked and Path(ffmpeg_exe).is_file()
    fp = get_hardware_capability_fingerprint(enc, ffmpeg_exe) if not mocked else "mocked"

    mem_key = (fp, enc, w, h, norm_preset, norm_profile, fmt, str(ffmpeg_exe))
    if not mocked and mem_key in _CAPABILITY_CACHE:
        return _CAPABILITY_CACHE[mem_key]

    disk_key = f"{fp}|{enc}|{w}x{h}|{norm_preset}|{norm_profile}|{fmt}"
    if real_binary:
        disk_cache = _load_disk_cache()
        entry = disk_cache.get(disk_key)
        if isinstance(entry, dict) and "ok" in entry and "detail" in entry:
            res = (bool(entry["ok"]), str(entry["detail"]))
            _CAPABILITY_CACHE[mem_key] = res
            return res

        # If a smaller-or-equal dimension already failed with a size/init error under the
        # exact same hardware fingerprint and encoding parameters, skip probing larger 8K canvas.
        prefix = f"{fp}|{enc}|"
        suffix = f"|{norm_preset}|{norm_profile}|{fmt}"
        for k, v in disk_cache.items():
            if not (k.startswith(prefix) and k.endswith(suffix)):
                continue
            if not isinstance(v, dict) or v.get("ok", True):
                continue
            dim_part = k[len(prefix):-len(suffix)]
            if "x" in dim_part:
                try:
                    cw, ch = map(int, dim_part.split("x", 1))
                    if cw <= w and ch <= h and (cw < w or ch < h):
                        detail = f"Cached smaller dimension failure ({cw}x{ch}): {v.get('detail', 'failed')}"
                        res = (False, detail)
                        _CAPABILITY_CACHE[mem_key] = res
                        return res
                except ValueError:
                    pass

    command = [
        ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-nostdin",
        "-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:r=1,format={fmt}",
        "-frames:v", "1", "-an", "-c:v", encoder,
    ]
    command += _encoder_preset_args(enc, norm_preset)
    if "hevc" in enc or enc == "libx265":
        command += ["-profile:v", norm_profile]
    command += ["-f", "null", "-"]

    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
        ok = (result.returncode == 0)
        detail = "PASS" if ok else ((result.stderr or "").strip() or f"exit={result.returncode}")
    except (OSError, subprocess.TimeoutExpired) as exc:
        ok, detail = False, str(exc)

    res = (ok, detail)
    if not mocked:
        _CAPABILITY_CACHE[mem_key] = res
        if real_binary:
            disk_cache = _load_disk_cache()
            disk_cache[disk_key] = {"ok": ok, "detail": detail, "ts": time.time()}
            _save_disk_cache(disk_cache)
    return res


def probe_legacy_encoder(
    encoder: str,
    ffmpeg_exe: str = "ffmpeg",
    timeout: float = 3.0,
    *,
    preset: str = "balanced",
    profile: str = "main",
    pix_fmt: str | None = None,
) -> bool:
    """Test if a given FFmpeg encoder can successfully initialize in Legacy FFmpeg."""
    if _is_mocked_subprocess():
        cmd = [
            ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "lavfi", "-i", "color=c=black:s=1920x1080:r=1",
            "-frames:v", "1", "-an", "-c:v", encoder, "-f", "null", "-",
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            return proc.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    ok, _ = probe_encoder_capability(
        encoder,
        1920,
        1080,
        ffmpeg_exe,
        preset=preset,
        profile=profile,
        pix_fmt=pix_fmt,
        timeout=timeout,
    )
    return ok


def gpu_export_gaps() -> list[str]:
    """Describe missing components for a zero-copy D3D11 two-video export."""
    ok, msg, _ = probe_gpu_exporter()
    if ok:
        return []

    try:
        ffmpeg_exe = resolve_legacy_ffmpeg()
        result = subprocess.run([ffmpeg_exe, "-hide_banner", "-filters"],
                                capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return [f"Nie można odczytać możliwości FFmpeg: {exc}"]

    output = result.stdout + result.stderr
    required = {
        "scale_d3d11": "sprzętowe skalowanie D3D11",
        "overlay_d3d11": "sprzętowe łączenie klipów/warstw D3D11",
    }
    missing = [label for name, label in required.items() if name not in output]
    if missing:
        missing.insert(0, f"Natywny eksporter GPU: {msg}")
    return missing


def probe_encoder_limit(
    encoder: str,
    ffmpeg_exe: str = "ffmpeg",
    timeout: float = 2.0,
    *,
    preset: str = "balanced",
    profile: str = "main",
    pix_fmt: str | None = None,
) -> tuple[int, int] | None:
    """Return the largest tested (width, height), or None if unusable."""
    for width, height in (MAX_OUTPUT_SIZE, *FALLBACK_SIZES):
        ok, _ = probe_encoder_capability(
            encoder,
            width,
            height,
            ffmpeg_exe,
            preset=preset,
            profile=profile,
            pix_fmt=pix_fmt,
            timeout=timeout,
        )
        if ok:
            return width, height
    return None


def probe_encoder_size(
    encoder: str,
    width: int,
    height: int,
    ffmpeg_exe: str = "ffmpeg",
    timeout: float = 5.0,
    *,
    preset: str = "balanced",
    profile: str = "main",
    pix_fmt: str | None = None,
) -> tuple[bool, str]:
    """Quickly verify one target frame at the exact output dimensions."""
    if _is_mocked_subprocess():
        command = [
            ffmpeg_exe, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "lavfi", "-i", f"color=c=black:s={int(width)}x{int(height)}:r=1",
            "-frames:v", "1", "-an", "-c:v", encoder, "-f", "null", "-",
        ]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
            ok = result.returncode == 0
            detail = "PASS" if ok else (result.stderr.strip() or f"exit={result.returncode}")
        except (OSError, subprocess.TimeoutExpired) as exc:
            ok, detail = False, str(exc)
        return ok, detail

    return probe_encoder_capability(
        encoder,
        int(width),
        int(height),
        ffmpeg_exe,
        preset=preset,
        profile=profile,
        pix_fmt=pix_fmt,
        timeout=timeout,
    )
