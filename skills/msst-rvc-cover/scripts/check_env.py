#!/usr/bin/env python3
"""Environment & cloud-bridge pre-flight doctor for Colab RVC Studio."""
from __future__ import annotations

import argparse
import pathlib
import shutil
import subprocess
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from _studio_config import build_proxy_env, load_studio_config


def _check_bin(exe: str) -> str | None:
    if pathlib.Path(exe).exists():
        return exe
    return shutil.which(exe)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify local & Colab cloud bridge readiness")
    ap.add_argument("--config", default=None, help="Optional path to studio_config.json")
    ap.add_argument("--skip-remote", action="store_true", help="Skip network checks against Colab / Drive")
    args = ap.parse_args()

    cfg = load_studio_config(args.config)
    ok = True
    print("============================================================")
    print("  Colab RVC Studio — Environment Doctor")
    print("============================================================")
    print(f"  Config file : {cfg['loaded_from'] or '(auto defaults)'}")
    print(f"  Python      : {sys.version.split()[0]}")
    print(f"  Proxy       : {cfg['proxy'] or '(direct / none detected)'}")
    print(f"  Models dir  : {cfg['models_dir']}")
    print(f"  Output dir  : {cfg['output_dir']}")
    print(f"  Drive root  : {cfg['rclone_remote']}:{cfg['drive_root']}/")
    print("------------------------------------------------------------")

    # 1. colab CLI
    colab_login_hint = "colab usage" if sys.platform == "win32" else "PYTHONUNBUFFERED=1 colab usage"
    colab_path = _check_bin(cfg["colab_exe"])
    if colab_path:
        print(f"  [OK] colab CLI   : {colab_path}")
        if not args.skip_remote:
            try:
                r = subprocess.run(
                    [colab_path, "usage"],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=20,
                )
                if r.returncode == 0:
                    first_lines = " | ".join(ln.strip() for ln in r.stdout.splitlines() if ln.strip())
                    print(f"  [OK] colab auth  : {first_lines}")
                else:
                    ok = False
                    combined = f"{r.stdout}\n{r.stderr}".lower()
                    if "authorize colab-cli" in combined or "authorization code" in combined:
                        print(f"  [FAIL] colab auth: not signed in! Run `{colab_login_hint}` to complete Google OAuth sign-in.")
                    else:
                        detail = (r.stderr.strip() or r.stdout.strip())[:140]
                        print(f"  [FAIL] colab auth: run `{colab_login_hint}` first ({detail})")
            except Exception as e:
                ok = False
                print(f"  [FAIL] colab auth: {e}")
    else:
        ok = False
        print(
            "  [FAIL] colab CLI : not found! Install via "
            "`uv tool install --with keyrings.alt google-colab-cli` "
            f"then sign in via `{colab_login_hint}`."
        )

    # 2. ffmpeg / ffprobe
    ff_path = _check_bin(cfg["ffmpeg_exe"])
    if ff_path:
        if "bluestacks" in ff_path.lower():
            print(f"  [WARN] ffmpeg    : {ff_path} (BlueStacks build lacks FLAC! Install full ffmpeg.)")
        else:
            r = subprocess.run([ff_path, "-version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
            ver = r.stdout.splitlines()[0] if r.stdout else "unknown"
            print(f"  [OK] ffmpeg      : {ff_path} ({ver[:55]})")
    else:
        hint = "sudo apt-get update && sudo apt-get install -y ffmpeg" if sys.platform.startswith("linux") else "winget install Gyan.FFmpeg / brew install ffmpeg"
        print(f"  [WARN] ffmpeg    : not found locally (install via `{hint}`).")

    # 3. Cloud AGY native `gdrive` plugin CLI (preferred on Cloud AGY Linux VMs!)
    gdrive_path = shutil.which("gdrive")
    has_gdrive_plugin = False
    if gdrive_path:
        try:
            rg = subprocess.run(
                [gdrive_path, "auth", "status"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=10,
            )
            g_out = f"{rg.stdout}\n{rg.stderr}"
            g_low = g_out.lower()
            is_logged_in = (
                rg.returncode == 0
                and "logged in" in g_low
                and "not logged in" not in g_low
                and "needs authentication" not in g_low
            )
            if is_logged_in:
                has_gdrive_plugin = True
                status_line = next((ln.strip() for ln in rg.stdout.splitlines() if ln.strip()), "Logged in")[:55]
                print(f"  [OK] gdrive CLI  : {gdrive_path} ({status_line})")
                print("         Tip (Cloud AGY): pull models/songs via `gdrive readonly ls/download`, run with `--no-drive-sync`, upload via `gdrive mutate upload`!")
            else:
                reason = next((ln.strip() for ln in g_out.splitlines() if ln.strip()), f"rc={rg.returncode}")[:80]
                print(f"  [INFO] gdrive CLI: found at {gdrive_path} but not signed in ({reason}; optional if using rclone or --no-drive-sync).")
        except Exception as e:
            print(f"  [INFO] gdrive CLI: status check skipped ({e}; optional if using rclone or --no-drive-sync).")

    # 4. rclone (optional if using gdrive plugin CLI or local-only --no-drive-sync)
    rc_path = _check_bin(cfg["rclone_exe"])
    rc_conf = pathlib.Path(cfg["rclone_conf"])
    has_rclone_bridge = False
    if rc_path:
        print(f"  [OK] rclone      : {rc_path}")
        if rc_conf.exists():
            print(f"  [OK] rclone.conf : {rc_conf}")
            if not args.skip_remote:
                remote_target = f"{cfg['rclone_remote']}:{cfg['drive_root']}"
                try:
                    r = subprocess.run(
                        [rc_path, "lsd", remote_target, "--config", str(rc_conf), "--contimeout", "10s", "--timeout", "20s"],
                        env=build_proxy_env(cfg),
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    if r.returncode == 0:
                        has_rclone_bridge = True
                        dirs = [ln.split()[-1] for ln in r.stdout.splitlines() if ln.strip()]
                        print(f"  [OK] Drive sync  : {remote_target} -> {dirs or '(empty folder)'}")
                    else:
                        print(f"  [WARN] Drive sync: cannot list {remote_target} ({r.stderr.strip().splitlines()[-1] if r.stderr.strip() else r.returncode})")
                        print("         Tip: pass --no-drive-sync if using local models or gdrive plugin CLI.")
                except Exception as e:
                    print(f"  [WARN] Drive sync check error: {e}")
            else:
                has_rclone_bridge = True
        else:
            print(f"  [INFO] rclone    : no rclone.conf at {rc_conf} (optional if using gdrive plugin CLI or --no-drive-sync).")
    else:
        if has_gdrive_plugin:
            print("  [INFO] rclone    : not installed (not needed — native `gdrive` plugin CLI is already available!).")
        else:
            print("  [INFO] rclone    : not found (optional; needed only for rclone Drive sync, skip with --no-drive-sync).")

    bridge_mode = "rclone auto-bridge" if has_rclone_bridge else ("Cloud AGY gdrive plugin CLI + --no-drive-sync" if has_gdrive_plugin else "local-only (--model-dir + --no-drive-sync)")
    print(f"  Drive mode  : {bridge_mode}")

    # 4. Local RVC models
    mdir = pathlib.Path(cfg["models_dir"])
    if mdir.exists():
        found_models = []
        for sub in sorted(mdir.iterdir()):
            if sub.is_dir():
                pths = list(sub.glob("*.pth"))
                idxs = list(sub.glob("*.index"))
                if pths:
                    found_models.append(f"{sub.name} ({len(pths)} pth, {len(idxs)} index)")
        print(f"  [OK] Local RVC   : {found_models or '(no models yet — put <name>/*.pth here or sync from Drive)'}")
    else:
        print(f"  [INFO] Local RVC : {mdir} does not exist yet (will be created on first run).")

    print("============================================================")
    print("  Result:", "READY TO ROCK!" if ok else "FIX [FAIL] ITEMS ABOVE FIRST")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
