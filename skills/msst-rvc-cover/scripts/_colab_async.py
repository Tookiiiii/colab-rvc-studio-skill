"""Proxy-resilient async Colab CLI helper (short-lived exec calls + retry)."""
from __future__ import annotations

import os
import pathlib
import subprocess
import sys
import tempfile
import time

from _studio_config import load_studio_config

_CFG = load_studio_config()
COLAB_EXE = _CFG["colab_exe"]


def set_colab_exe(path: str) -> None:
    global COLAB_EXE
    COLAB_EXE = path


def colab_cmd(args: list[str], timeout: int = 45, retries: int = 6) -> subprocess.CompletedProcess:
    last = None
    for attempt in range(1, retries + 1):
        try:
            res = subprocess.run(
                [COLAB_EXE] + args,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
            if res.returncode == 0:
                return res
            last = res
            combined = f"{res.stdout}\n{res.stderr}".lower()
            if "authorize colab-cli" in combined or "enter the authorization code" in combined:
                break
        except subprocess.TimeoutExpired:
            last = None
        if attempt < retries:
            time.sleep(2 * attempt)
    if last is not None:
        raise RuntimeError(
            f"colab {' '.join(args)} failed (rc={last.returncode}):\n{last.stdout[-600:]}\n{last.stderr[-600:]}"
        )
    raise RuntimeError(f"colab {' '.join(args)} timed out after {retries} retries")


def ensure_session(session: str, gpu: str = "T4") -> None:
    try:
        res = colab_cmd(["sessions"], timeout=30, retries=2)
    except RuntimeError as e:
        msg = str(e).lower()
        if any(
            k in msg
            for k in (
                "login",
                "auth",
                "authorize",
                "authorization code",
                "credential",
                "token",
                "unauthorized",
                "not found",
                "eof",
            )
        ):
            login_cmd = "colab usage" if sys.platform == "win32" else "PYTHONUNBUFFERED=1 colab usage"
            raise RuntimeError(
                "colab CLI authentication/binary check failed. "
                "Install via `uv tool install --with keyrings.alt google-colab-cli` "
                f"and complete Google OAuth sign-in via `{login_cmd}` (Windows: `colab usage`) first!\nDetails: {e}"
            ) from e
        raise
    if f"[{session}]" not in res.stdout:
        print(f"▶ Provisioning Colab {gpu} session '{session}'...", flush=True)
        colab_cmd(["new", "-s", session, "--gpu", gpu], timeout=120, retries=3)
        print(f"✅ Session '{session}' READY.", flush=True)
    else:
        print(f"♻️ Reusing active session '{session}'.", flush=True)


def _exec_short(session: str, code: str, timeout: int = 35) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
        tf.write(code)
        lp = tf.name
    try:
        res = colab_cmd(["exec", "-s", session, "--timeout", "25", "-f", lp], timeout=timeout, retries=6)
        return res.stdout
    finally:
        if os.path.exists(lp):
            os.remove(lp)
