"""Portable configuration, proxy detection, and tool path discovery for Colab RVC Studio."""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import sys
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _resolve_path(val: str, base: pathlib.Path) -> pathlib.Path:
    p = pathlib.Path(os.path.expanduser(val))
    return p if p.is_absolute() else (base / p).resolve()


def _find_colab_exe(configured: str = "") -> str:
    if configured:
        return os.path.expanduser(configured)
    env_val = os.environ.get("COLAB_EXE", "").strip()
    if env_val:
        return os.path.expanduser(env_val)
    found = shutil.which("colab")
    if found:
        return found
    home = pathlib.Path.home()
    exe_name = "colab.exe" if sys.platform == "win32" else "colab"
    candidates = [
        home / ".local" / "bin" / exe_name,
        home / ".cargo" / "bin" / exe_name,
        home / "go" / "bin" / exe_name,
        pathlib.Path("/usr/local/bin") / exe_name,
    ]
    for c in candidates:
        if c.exists():
            return str(c)
    return "colab"


def _find_rclone_exe(configured: str = "") -> str:
    if configured:
        return os.path.expanduser(configured)
    env_val = os.environ.get("RCLONE_EXE", "").strip()
    if env_val:
        return os.path.expanduser(env_val)
    found = shutil.which("rclone")
    if found:
        return found
    local_bin = REPO_ROOT / "bin" / ("rclone.exe" if sys.platform == "win32" else "rclone")
    if local_bin.exists():
        return str(local_bin)
    return "rclone"


def _find_rclone_conf(configured: str = "") -> str:
    if configured:
        return os.path.expanduser(configured)
    env_val = os.environ.get("RCLONE_CONF", "").strip()
    if env_val:
        return os.path.expanduser(env_val)
    default_conf = pathlib.Path.home() / ".config" / "rclone" / "rclone.conf"
    if default_conf.exists():
        return str(default_conf)
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            cand = pathlib.Path(appdata) / "rclone" / "rclone.conf"
            if cand.exists():
                return str(cand)
    return str(default_conf)


def _find_ffmpeg(name: str, configured: str = "", env_key: str = "") -> str:
    if configured:
        return os.path.expanduser(configured)
    if env_key and os.environ.get(env_key, "").strip():
        return os.path.expanduser(os.environ[env_key].strip())
    found = shutil.which(name)
    # On Windows, avoid BlueStacks stripped ffmpeg builds if another ffmpeg exists on PATH
    if found and sys.platform == "win32" and "bluestacks" in found.lower():
        for directory in os.environ.get("PATH", "").split(os.pathsep):
            if not directory or "bluestacks" in directory.lower():
                continue
            cand = pathlib.Path(directory) / f"{name}.exe"
            if cand.exists():
                return str(cand)
    return found or name


def detect_proxy(configured: str = "") -> str:
    """Return proxy URL from explicit config, env vars, or Windows system Internet Settings."""
    if configured:
        return configured if configured.startswith(("http://", "https://", "socks")) else f"http://{configured}"
    for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        v = os.environ.get(key, "").strip()
        if v:
            return v
    if sys.platform == "win32":
        try:
            import winreg

            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
            ) as k:
                enabled, _ = winreg.QueryValueEx(k, "ProxyEnable")
                server, _ = winreg.QueryValueEx(k, "ProxyServer")
                if enabled and server:
                    # Handle per-protocol strings like "http=127.0.0.1:7890;https=127.0.0.1:7890"
                    if "=" in server and "://" not in server:
                        parts = dict(p.split("=", 1) for p in server.split(";") if "=" in p)
                        server = parts.get("https") or parts.get("http") or next(iter(parts.values()))
                    return server if "://" in server else f"http://{server}"
        except Exception:
            pass
    return ""


def load_studio_config(config_path: str | None = None) -> dict[str, Any]:
    """Load portable config from JSON + env overrides + auto-detected defaults."""
    candidates: list[pathlib.Path] = []
    if config_path:
        candidates.append(pathlib.Path(os.path.expanduser(config_path)))
    env_cfg = os.environ.get("COLAB_STUDIO_CONFIG", "").strip()
    if env_cfg:
        candidates.append(pathlib.Path(os.path.expanduser(env_cfg)))
    candidates.extend([
        pathlib.Path.cwd() / "studio_config.json",
        REPO_ROOT / "studio_config.json",
        pathlib.Path.home() / ".config" / "colab-rvc-studio" / "config.json",
    ])

    raw: dict[str, Any] = {}
    # If invoked directly from an installed skill dir (e.g. ~/.gemini/config/skills/msst-rvc-cover/scripts/)
    # without a local studio_config.json, keep models/output inside the user's current workspace (cwd)!
    in_skill_dir = REPO_ROOT.name == "msst-rvc-cover" and (REPO_ROOT / "SKILL.md").exists()
    base_dir = pathlib.Path.cwd() if in_skill_dir else REPO_ROOT
    loaded_from = ""
    for cand in candidates:
        if cand.exists() and cand.is_file():
            raw = json.loads(cand.read_text(encoding="utf-8"))
            base_dir = cand.resolve().parent
            loaded_from = str(cand.resolve())
            break

    def _get(key: str, env_key: str, default: str) -> str:
        ev = os.environ.get(env_key, "").strip()
        if ev:
            return ev
        v = str(raw.get(key, "") or "").strip()
        return v or default

    models_dir = _resolve_path(_get("models_dir", "COLAB_STUDIO_MODELS_DIR", "./models"), base_dir)
    gsv_models_dir = _resolve_path(_get("gsv_models_dir", "COLAB_STUDIO_GSV_MODELS_DIR", "./gsv_models"), base_dir)
    gsv_refs_dir = _resolve_path(_get("gsv_refs_dir", "COLAB_STUDIO_GSV_REFS_DIR", "./refs"), base_dir)
    output_dir = _resolve_path(_get("output_dir", "COLAB_STUDIO_OUTPUT_DIR", "./output"), base_dir)

    return {
        "loaded_from": loaded_from,
        "repo_root": REPO_ROOT,
        "colab_exe": _find_colab_exe(str(raw.get("colab_exe", "") or "")),
        "rclone_exe": _find_rclone_exe(str(raw.get("rclone_exe", "") or "")),
        "rclone_conf": _find_rclone_conf(str(raw.get("rclone_conf", "") or "")),
        "rclone_remote": _get("rclone_remote", "COLAB_STUDIO_RCLONE_REMOTE", "gdrive"),
        "drive_root": _get("drive_root", "COLAB_STUDIO_DRIVE_ROOT", "AI_Voice_Studio").strip("/"),
        "ffmpeg_exe": _find_ffmpeg("ffmpeg", str(raw.get("ffmpeg_exe", "") or ""), "FFMPEG_EXE"),
        "ffprobe_exe": _find_ffmpeg("ffprobe", str(raw.get("ffprobe_exe", "") or ""), "FFPROBE_EXE"),
        "models_dir": models_dir,
        "gsv_models_dir": gsv_models_dir,
        "gsv_refs_dir": gsv_refs_dir,
        "output_dir": output_dir,
        "default_gpu": _get("default_gpu", "COLAB_STUDIO_DEFAULT_GPU", "T4"),
        "proxy": detect_proxy(str(raw.get("proxy", "") or "")),
    }


def build_proxy_env(cfg: dict[str, Any]) -> dict[str, str]:
    env = os.environ.copy()
    px = cfg.get("proxy") or detect_proxy()
    if px:
        env["HTTP_PROXY"] = px
        env["HTTPS_PROXY"] = px
    return env
