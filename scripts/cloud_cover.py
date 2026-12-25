#!/usr/bin/env python3
"""
Zero-Click Cloud MSST 5-Step + 0ms Zero-Drift Applio RVC Cover Workflow
(Google Colab GPU + Optional Local rclone Bridge — Portable Open-Source Edition)

Key guarantees:
  1. Zero-click local bridge: never installs/runs rclone inside Colab (avoids abuse termination),
     never uses interactive colab drivemount popups. Works local-only (--no-drive-sync) or with Drive.
  2. 5-step MSST (--preset huaguan default: inst_v1e complementary pair -> aufr33_viperx -> anvuew -> aufr33)
     with --normalization 1.0, --use_autocast, stem-tag regex & RMS guard on Steps 4-5.
  3. Automatic 1-line 0ms zero-drift patch on Applio rvc/infer/pipeline.py (self.window * 2) + 5-point drift check.
  4. Optional --auto-patch-crepe surgical quiet-valley crossfade for extreme 700Hz+ octave-halving belts.
  5. Zero-post 3-track stereo 32-bit float addition + pure uniform linear peak scaling (-1.0 dBFS).
  6. Always stops Colab GPU in finally (unless --keep-alive) & sweeps [?] orphan GPUs to protect Compute Units.

Examples:
  python -u scripts/cloud_cover.py --song "path/to/song.mp3" --model MyVoice --gpu T4
  python -u scripts/cloud_cover.py --song "path/to/song.flac" --model MyVoice --auto-patch-crepe --gpu T4
  python -u scripts/cloud_cover.py --song "path/to/song.mp3" --model-dir "./models/MyVoice" --no-drive-sync
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _colab_async as ca
from _colab_async import _exec_short, colab_cmd, ensure_session
from _studio_config import build_proxy_env, load_studio_config

CFG_STUDIO = load_studio_config()


def run_rclone(args: list[str], timeout: int = 300, check: bool = True):
    rclone_exe = CFG_STUDIO["rclone_exe"]
    rclone_conf = CFG_STUDIO["rclone_conf"]
    if not (shutil.which(rclone_exe) or os.path.exists(rclone_exe)) or not os.path.exists(rclone_conf):
        raise RuntimeError(
            "rclone is not installed or rclone.conf is missing. "
            "On Cloud AGY with the `gdrive` plugin, download models/songs with `gdrive readonly download` and run with `--model-dir ... --no-drive-sync`; "
            "otherwise place models locally or run `rclone config`."
        )
    win_flags = ["--multi-thread-streams", "0", "--local-no-preallocate", "--local-no-sparse"] if sys.platform == "win32" else []
    cmd = [rclone_exe] + args + ["--config", rclone_conf] + win_flags + ["--contimeout", "10s", "--timeout", "120s"]
    print(f"☁️ rclone {' '.join(args)}", flush=True)
    r = subprocess.run(cmd, env=build_proxy_env(CFG_STUDIO), capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"rclone failed ({r.returncode}):\n{r.stderr[-1000:]}")
    return r


def safe_slug(text: str) -> str:
    s = re.sub(r"[^\w\-\u4e00-\u9fff]+", "_", text).strip("_")
    return s or "song"


def resolve_song(song_arg: str, remote: str, drive_root: str) -> pathlib.Path:
    if song_arg.lower().startswith("drive:"):
        fname = song_arg[6:].lstrip("/")
        cache_dir = pathlib.Path(CFG_STUDIO["output_dir"]) / "_drive_songs"
        cache_dir.mkdir(parents=True, exist_ok=True)
        dst = cache_dir / pathlib.Path(fname).name
        if not dst.exists() or dst.stat().st_size == 0:
            run_rclone(["copyto", f"{remote}:{drive_root}/MSST/input/{fname}", str(dst)], timeout=180)
        assert dst.exists() and dst.stat().st_size > 0, f"Failed to fetch song from Drive: {fname}"
        return dst
    p = pathlib.Path(os.path.expanduser(song_arg))
    assert p.exists() and p.is_file(), f"Song file not found: {p}"
    return p


def ensure_model_cached(model_name: str, model_dir_override: str, remote: str, drive_root: str, allow_drive: bool) -> list[pathlib.Path]:
    if model_dir_override:
        mdir = pathlib.Path(os.path.expanduser(model_dir_override))
        assert mdir.exists() and mdir.is_dir(), f"Model directory not found: {mdir}"
        files = sorted([p for p in mdir.iterdir() if p.is_file() and p.suffix.lower() in (".pth", ".index")])
        assert any(p.suffix.lower() == ".pth" for p in files), f"No .pth found in {mdir}"
        print(f"♻️ Using local model dir '{mdir}': {[p.name for p in files]}", flush=True)
        return files

    mdir = pathlib.Path(CFG_STUDIO["models_dir"]) / model_name
    mdir.mkdir(parents=True, exist_ok=True)
    existing = sorted([p for p in mdir.iterdir() if p.is_file() and p.suffix.lower() in (".pth", ".index")])
    if any(p.suffix.lower() == ".pth" for p in existing):
        print(f"♻️ Using cached model '{model_name}': {[p.name for p in existing]}", flush=True)
        return existing
    if not allow_drive:
        raise FileNotFoundError(
            f"No .pth found in {mdir} and Drive sync is disabled. Put your .pth (and optional .index) into {mdir} or pass --model-dir."
        )
    print(f"☁️ Downloading model '{model_name}' from {remote}:{drive_root}/RVC/models/{model_name}...", flush=True)
    run_rclone(["copy", f"{remote}:{drive_root}/RVC/models/{model_name}", str(mdir), "--transfers", "2"], timeout=600)
    files = sorted([p for p in mdir.iterdir() if p.is_file() and p.suffix.lower() in (".pth", ".index")])
    assert any(p.suffix.lower() == ".pth" for p in files), f"No .pth found for model '{model_name}' in {mdir}"
    print(f"✓ Cached model '{model_name}': {[p.name for p in files]}", flush=True)
    return files


def upload_chunked(session: str, local_path: pathlib.Path, remote_path: str, tag: str):
    data = local_path.read_bytes()
    md5_local = hashlib.md5(data).hexdigest()

    chk_existing = _exec_short(
        session,
        f'import hashlib, os\n'
        f'p={remote_path!r}\n'
        f'if os.path.exists(p) and hashlib.md5(open(p,"rb").read()).hexdigest()=={md5_local!r}:\n'
        f'    print("ALREADY_MATCH")\n'
        f'else:\n'
        f'    print("NEED_UPLOAD")',
        timeout=30,
    )
    if "ALREADY_MATCH" in chk_existing:
        print(f"♻️ Remote already has exact {local_path.name} (md5={md5_local[:8]}), skipping upload!", flush=True)
        return

    size_mb = len(data) / 1024 / 1024
    chunk_size = 15 * 1024 * 1024
    if len(data) <= chunk_size:
        print(f"▶ Uploading {local_path.name} ({size_mb:.2f} MB) -> {remote_path}...", flush=True)
        colab_cmd(["upload", "-s", session, str(local_path), remote_path], timeout=300, retries=6)
        chk = _exec_short(
            session,
            f'import hashlib; m=hashlib.md5(open({remote_path!r},"rb").read()).hexdigest(); print(m); assert m=={md5_local!r}',
            timeout=30,
        ).strip()
        print(f"  ✓ Verified {local_path.name} (md5={chk[:8]})", flush=True)
        return

    chunks = [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]
    print(f"▶ Uploading {local_path.name} ({size_mb:.2f} MB) in {len(chunks)} chunks...", flush=True)
    for idx, ch in enumerate(chunks):
        with tempfile.NamedTemporaryFile(delete=False) as tf:
            tf.write(ch)
            lp = tf.name
        try:
            colab_cmd(["upload", "-s", session, lp, f"/content/up_{tag}_{idx:03d}"], timeout=300, retries=6)
            if (idx + 1) % 5 == 0 or (idx + 1) == len(chunks):
                print(f"  ✓ chunk {idx + 1}/{len(chunks)}", flush=True)
        finally:
            if os.path.exists(lp):
                os.remove(lp)

    merge_code = f'''import glob, hashlib, os
os.makedirs(os.path.dirname({remote_path!r}), exist_ok=True)
parts = sorted(glob.glob("/content/up_{tag}_*"))
with open({remote_path!r}, "wb") as out:
    for p in parts:
        out.write(open(p, "rb").read())
        os.remove(p)
m = hashlib.md5(open({remote_path!r}, "rb").read()).hexdigest()
print("MERGED_MD5:", m, "MATCH:", m == {md5_local!r})
assert m == {md5_local!r}
'''
    print("  " + _exec_short(session, merge_code, timeout=60).strip(), flush=True)


def http_download_text(session: str, remote_path: str) -> str | None:
    with tempfile.NamedTemporaryFile(delete=False) as tf:
        lp = tf.name
    try:
        r = subprocess.run(
            [ca.COLAB_EXE, "download", "-s", session, remote_path, lp],
            capture_output=True,
            text=True,
            timeout=30,
        )
        if r.returncode == 0 and os.path.exists(lp):
            return pathlib.Path(lp).read_text(encoding="utf-8", errors="replace")
        return None
    except Exception:
        return None
    finally:
        if os.path.exists(lp):
            os.remove(lp)


def session_alive(session: str) -> bool:
    try:
        r = subprocess.run([ca.COLAB_EXE, "sessions"], capture_output=True, text=True, timeout=25)
        if r.returncode != 0:
            return True
        return session in r.stdout
    except Exception:
        return True


def build_worker_code(cfg: dict) -> str:
    payload_b64 = base64.b64encode(json.dumps(cfg, ensure_ascii=False).encode("utf-8")).decode("ascii")
    return f'''import base64
import glob
import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time
import traceback

CFG = json.loads(base64.b64decode("{payload_b64}").decode("utf-8"))
LOG_FILE = "/content/cover_job.log"
DONE_FILE = "/content/cover_job.done"
OUT_DIR = "/content/cover_out"
MODELS_CACHE = "/content/msst_models"

_CURRENT_STAGE = "init"
_STOP_HB = threading.Event()


def log(msg):
    line = f"[{{time.strftime('%H:%M:%S')}}] {{msg}}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\\n")
    except Exception:
        pass


def _heartbeat_loop():
    t0 = time.time()
    while not _STOP_HB.wait(15.0):
        elapsed = int(time.time() - t0)
        log(f"[heartbeat +{{elapsed}}s] stage={{_CURRENT_STAGE}}")


def sh(cmd, cwd=None, env=None, check=True):
    log(f">>> {{cmd}}")
    r = subprocess.run(cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        if r.stdout:
            log("STDOUT: " + r.stdout[-800:])
        if r.stderr:
            log("STDERR: " + r.stderr[-1500:])
        if check:
            raise RuntimeError(f"Command failed ({{r.returncode}}): {{cmd}}")
    return r


def find_model(all_models_txt: str, patterns: list[str], fallback: str) -> str:
    lines = [ln.strip() for ln in all_models_txt.splitlines() if ln.strip()]
    for pat in patterns:
        for ln in lines:
            tok = ln.split()[0]
            if pat.lower() in tok.lower():
                return tok
    return fallback


def pick_stem(directory: str, prefer_keywords: list[str], exclude_keywords: list[str] = None) -> str | None:
    exclude_clean = [e.strip("_()").lower() for e in (exclude_keywords or [])]
    files = sorted(glob.glob(f"{{directory}}/*.wav"))

    def extract_tag(path: str) -> str:
        bn = os.path.basename(path)
        tags = re.findall(r"_\\(([^)]+)\\)_", bn)
        return tags[-1].strip().lower() if tags else bn.lower()

    tagged = [(f, extract_tag(f)) for f in files]
    log(f"  stems in {{directory}}: {{[(os.path.basename(f), t) for f, t in tagged]}}")
    # Pass 1: exact tag match (never collides on 'no vocals' vs 'vocals' or model name)
    for kw in prefer_keywords:
        kl = kw.strip("_()").lower()
        for f, tag in tagged:
            if tag == kl and tag not in exclude_clean:
                log(f"  -> picked (exact tag={{tag}}): {{os.path.basename(f)}}")
                return f
    # Pass 2: substring match on extracted tag only
    for kw in prefer_keywords:
        kl = kw.strip("_()").lower()
        for f, tag in tagged:
            if kl in tag and not any(ex == tag or ex in tag for ex in exclude_clean):
                log(f"  -> picked (sub tag={{tag}}): {{os.path.basename(f)}}")
                return f
    # Pass 3: non-excluded tag fallback
    for f, tag in tagged:
        if not any(ex == tag for ex in exclude_clean):
            log(f"  -> picked (non-excluded tag={{tag}}): {{os.path.basename(f)}}")
            return f
    return files[0] if files else None


def paired_stems(directory):
    # Both historical MSST runs wrote both stems. Use only the last writer.
    found = {{}}
    for path in glob.glob(os.path.join(directory, "*.wav")):
        tags = re.findall(r"_\\(([^)]+)\\)_", os.path.basename(path))
        tag = tags[-1].strip().lower() if tags else ""
        role = {{"other": "bed", "instrumental": "bed", "vocals": "voice"}}.get(tag)
        if role in found:
            raise RuntimeError(f"Ambiguous MSST pair in {{directory}}")
        if role:
            found[role] = path
    if set(found) != {{"bed", "voice"}}:
        raise RuntimeError(f"Missing exact instrumental/vocals pair in {{directory}}")
    return found["bed"], found["voice"]


def wav_rms_db(path: str) -> float:
    import math, numpy as np, soundfile as sf
    data, _ = sf.read(path, dtype="float32")
    rms = float(np.sqrt(np.mean(data ** 2)))
    return round(20.0 * math.log10(rms + 1e-12), 2)


def pick_clean_vocal_stem(directory: str, prefer_keywords: list[str], exclude_keywords: list[str] = None) -> str | None:
    """For dereverb/denoise/debleed stages on an isolated vocal track:
    logs exact dBFS of every stem and verifies the selected clean vocal is the louder stem
    (so reused YAML tags like Vocals/Instrumental on debleed models can NEVER pick the removed residual!)."""
    files = sorted(glob.glob(f"{{directory}}/*.wav"))
    if not files:
        return None
    if len(files) == 1:
        return files[0]
    scored = []
    for f in files:
        try:
            db = wav_rms_db(f)
        except Exception:
            db = -99.0
        scored.append((db, f))
    scored.sort(reverse=True)
    log("  stem RMS levels: " + ", ".join(f"{{os.path.basename(f)}}={{db:.2f}}dB" for db, f in scored))
    cand = pick_stem(directory, prefer_keywords, exclude_keywords)
    loudest_db, loudest_f = scored[0]
    cand_db = next((db for db, f in scored if f == cand), -99.0)
    if cand and (loudest_db - cand_db) > 4.0:
        log(f"  ⚠️ RMS guard override: tag-picked {{os.path.basename(cand)}} ({{cand_db:.2f}}dB) is {{loudest_db-cand_db:.1f}}dB quieter than {{os.path.basename(loudest_f)}} ({{loudest_db:.2f}}dB) -> using louder clean vocal!")
        return loudest_f
    return cand or loudest_f


def main():
    global _CURRENT_STAGE
    t0 = time.time()
    hb = threading.Thread(target=_heartbeat_loop, daemon=True)
    hb.start()
    try:
        for p in (LOG_FILE, DONE_FILE):
            if os.path.exists(p):
                os.remove(p)
        if os.path.exists(OUT_DIR):
            shutil.rmtree(OUT_DIR)
        os.makedirs(OUT_DIR, exist_ok=True)
        os.makedirs(MODELS_CACHE, exist_ok=True)

        song_in = CFG["remote_song"]
        model_dir = CFG["remote_model_dir"]
        base_tag = CFG["base_tag"]
        pitch = int(CFG["pitch"])
        preset = str(CFG.get("preset", "hybrid"))
        f0_method = str(CFG.get("f0_method", "rmvpe"))
        index_rate = float(CFG["index_rate"])
        vol_env = float(CFG["volume_envelope"])
        protect = float(CFG["protect"])
        vocal_target_rms = float(CFG.get("vocal_target_rms", -12.15))
        extra_dereverb = bool(CFG.get("extra_dereverb", False))
        auto_patch_crepe = bool(CFG.get("auto_patch_crepe", False))
        keep_stems = bool(CFG["keep_stems"])
        download_wav = bool(CFG["download_wav"])
        extract_dry_only = bool(CFG.get("extract_dry_only", False))

        assert os.path.exists(song_in), f"Missing input song: {{song_in}}"
        pth_src = ""
        idx_src = ""
        if not extract_dry_only:
            pths = sorted(glob.glob(f"{{model_dir}}/*.pth"))
            idxs = sorted(glob.glob(f"{{model_dir}}/*.index"))
            assert pths, f"No .pth model found in {{model_dir}}"
            pth_src = pths[0]
            idx_src = idxs[0] if idxs else ""
        log(f"Song: {{song_in}} ({{os.path.getsize(song_in)/1024/1024:.2f}} MB), extract_dry_only={{extract_dry_only}}")
        if pth_src:
            log(f"Model: {{os.path.basename(pth_src)}}, index={{os.path.basename(idx_src) if idx_src else 'NONE'}}")

        # 1. Install audio-separator into system Python (reuses preinstalled PyTorch+CUDA)
        _CURRENT_STAGE = "1/6 install audio-separator"
        SEP_BIN = shutil.which("audio-separator")
        if not SEP_BIN:
            sh("pip install --no-cache-dir -q 'audio-separator[gpu]'")
            SEP_BIN = shutil.which("audio-separator")
        assert SEP_BIN, "audio-separator binary not found!"

        sep_help = sh(f'"{{SEP_BIN}}" --help', check=False).stdout
        flags = [f'--model_file_dir "{{MODELS_CACHE}}"']
        if "--mdxc_batch_size" in sep_help:
            flags.append("--mdxc_batch_size 4")
        if "--mdxc_overlap" in sep_help:
            flags.append("--mdxc_overlap 4")
        if "--use_autocast" in sep_help:
            flags.append("--use_autocast")
        if "--normalization" in sep_help:
            flags.append("--normalization 1.0")
        sep_flags = " ".join(flags)
        log(f"audio-separator flags='{{sep_flags}}'")

        models_list = sh(f'"{{SEP_BIN}}" --list_models', check=False).stdout
        if preset == "hybrid":
            m_inst = find_model(models_list, ["bs_roformer_instrumental_resurrection_unwa", "melband_roformer_inst_v1e_plus", "melband_roformer_inst_v1e"], "bs_roformer_instrumental_resurrection_unwa.ckpt")
            m_voc = find_model(models_list, ["bs_roformer_vocals_revive_v2_unwa", "bs_roformer_vocals_resurrection_unwa", "melband_roformer_big_beta5e"], "bs_roformer_vocals_revive_v2_unwa.ckpt")
            m_kar = find_model(models_list, ["mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956"], "mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956.ckpt")
            m_der = find_model(models_list, ["dereverb_mel_band_roformer_anvuew_sdr_19.1729"], "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt")
            m_den = find_model(models_list, ["denoise_mel_band_roformer_aufr33_sdr_27.9959", "denoise_mel_band_roformer_aufr33"], "denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt")
        elif preset == "sota2026":
            m_inst = find_model(models_list, ["bs_roformer_instrumental_resurrection_unwa", "melband_roformer_inst_v1e_plus", "melband_roformer_inst_v1e"], "bs_roformer_instrumental_resurrection_unwa.ckpt")
            m_voc = find_model(models_list, ["bs_roformer_vocals_revive_v2_unwa", "bs_roformer_vocals_resurrection_unwa", "melband_roformer_big_beta6x"], "bs_roformer_vocals_revive_v2_unwa.ckpt")
            m_kar = find_model(models_list, ["bs_roformer_karaoke_frazer_becruily", "mel_band_roformer_karaoke_becruily", "mel_band_roformer_karaoke_gabox_v2"], "bs_roformer_karaoke_frazer_becruily.ckpt")
            m_der = find_model(models_list, ["dereverb-echo_mel_band_roformer_sdr_13.4843_v2", "dereverb_super_big_mbr_ep_346", "dereverb_mel_band_roformer_anvuew_sdr_19.1729"], "dereverb-echo_mel_band_roformer_sdr_13.4843_v2.ckpt")
            m_den = find_model(models_list, ["mel_band_roformer_denoise_debleed_gabox", "mel_band_roformer_bleed_suppressor_v1", "denoise_mel_band_roformer_aufr33_sdr_27.9959"], "mel_band_roformer_denoise_debleed_gabox.ckpt")
        else:
            m_inst = find_model(models_list, ["melband_roformer_inst_v1e", "inst_v1e"], "melband_roformer_inst_v1e.ckpt")
            m_voc = find_model(models_list, ["melband_roformer_big_beta5e", "big_beta5e"], "melband_roformer_big_beta5e.ckpt")
            m_kar = find_model(models_list, ["mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956"], "mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956.ckpt")
            m_der = find_model(models_list, ["dereverb_mel_band_roformer_anvuew_sdr_19.1729"], "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt")
            m_den = find_model(models_list, ["denoise_mel_band_roformer_aufr33_sdr_27.9959", "denoise_mel_band_roformer_aufr33"], "denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt")
        m_ext = find_model(models_list, ["dereverb-echo_mel_band_roformer_sdr_13.4843_v2", "dereverb-echo_mel_band_roformer_sdr_10.0169", "dereverb_echo_mbr_fused"], "dereverb-echo_mel_band_roformer_sdr_13.4843_v2.ckpt")
        paired = preset in ("huaguan", "beta5e_pair")
        if paired:
            m_inst = m_voc = "melband_roformer_inst_v1e.ckpt" if preset == "huaguan" else "melband_roformer_big_beta5e.ckpt"
            m_kar = "mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956.ckpt"
            m_der = "dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt"
            m_den = "denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt"
            log("Using a single separation for both stems; no first-pass overwrite.")
        log(
            f"Selected 5-step MSST models (preset={{preset}}):\\n"
            f"  1) Inst:     {{m_inst}}\\n"
            f"  2) Vocals:   {{m_voc}}\\n"
            f"  3) Karaoke:  {{m_kar}}\\n"
            f"  4) Dereverb: {{m_der}}\\n"
            f"  5) Denoise:  {{m_den}}"
            + (f"\\n  5B) Extra:   {{m_ext}}" if extra_dereverb else "")
        )

        work = "/content/msst_work"
        if os.path.exists(work):
            shutil.rmtree(work)
        d1, d2, d3, d4, d5, d6 = (f"{{work}}/1_inst", f"{{work}}/2_vocals", f"{{work}}/3_karaoke", f"{{work}}/4_dereverb", f"{{work}}/5_denoise", f"{{work}}/6_extra")
        for d in (work, d1, d2, d3, d4, d5, d6):
            os.makedirs(d, exist_ok=True)

        # Step 1: Accompaniment
        step1_other = None
        if not extract_dry_only and not paired:
            _CURRENT_STAGE = "2a/6 MSST 1/5: accompaniment"
            sh(f'"{{SEP_BIN}}" "{{song_in}}" -m "{{m_inst}}" --output_dir "{{d1}}" --output_format WAV {{sep_flags}}')
            raw1 = pick_stem(d1, ["instrumental", "other", "no vocals", "no_vocals"], exclude_keywords=["vocals", "vocal"])
            assert raw1, "MSST Step 1 accompaniment missing!"
            step1_other = f"{{work}}/step1_other.wav"
            shutil.copy2(raw1, step1_other)
            log(f"OK Step 1: {{os.path.basename(raw1)}} -> step1_other.wav")

        # Step 2: Vocals
        _CURRENT_STAGE = "2b/6 MSST 2/5: vocals"
        sh(f'"{{SEP_BIN}}" "{{song_in}}" -m "{{m_voc}}" --output_dir "{{d2}}" --output_format WAV {{sep_flags}}')
        if paired:
            raw1, raw2 = paired_stems(d2)
            if not extract_dry_only:
                step1_other = f"{{work}}/step1_other.wav"
                shutil.copy2(raw1, step1_other)
            log(f"Paired MSST: {{os.path.basename(raw1)}} + {{os.path.basename(raw2)}}")
        else:
            raw2 = pick_stem(d2, ["vocals", "vocal"], exclude_keywords=["other", "instrumental", "no vocals", "no_vocals"])
        assert raw2, "MSST Step 2 vocals missing!"
        step2_vocals = f"{{work}}/step2_vocals.wav"
        shutil.copy2(raw2, step2_vocals)
        log(f"OK Step 2: {{os.path.basename(raw2)}} -> step2_vocals.wav")

        # Step 3: Karaoke lead vs backing harmony (on cleanly named step2_vocals.wav)
        _CURRENT_STAGE = "2c/6 MSST 3/5: karaoke lead & harmony"
        sh(f'"{{SEP_BIN}}" "{{step2_vocals}}" -m "{{m_kar}}" --output_dir "{{d3}}" --output_format WAV {{sep_flags}}')
        raw3_lead = pick_stem(d3, ["vocals", "karaoke", "lead", "lead_vocals", "lead vocals"], exclude_keywords=["instrumental", "other", "backing", "no vocals", "no_vocals"])
        raw3_harm = pick_stem(d3, ["instrumental", "other", "backing", "backing_vocals", "backing vocals", "no vocals", "no_vocals"], exclude_keywords=["vocals", "karaoke", "lead"])
        assert raw3_lead, "MSST Step 3 lead missing!"
        if paired and (not raw3_harm or raw3_harm == raw3_lead):
            raise RuntimeError("Historical mix needs separate karaoke and backing tracks")
        step3_karaoke = f"{{work}}/step3_karaoke.wav"
        shutil.copy2(raw3_lead, step3_karaoke)
        step3_harmony = None
        if raw3_harm and raw3_harm != raw3_lead:
            step3_harmony = f"{{work}}/step3_vocals_other.wav"
            shutil.copy2(raw3_harm, step3_harmony)
        try:
            lead_db = wav_rms_db(step3_karaoke)
            harm_db = wav_rms_db(step3_harmony) if step3_harmony else -99.0
            log(f"  Step 3 RMS: lead={{lead_db:.2f}}dB, harmony={{harm_db:.2f}}dB")
        except Exception:
            pass
        log(f"OK Step 3: lead={{os.path.basename(raw3_lead)}} -> step3_karaoke.wav, harmony={{os.path.basename(raw3_harm) if step3_harmony else None}}")

        # Step 4: Dereverb (on step3_karaoke.wav -> step4_noreverb.wav)
        _CURRENT_STAGE = "2d/6 MSST 4/5: dereverb lead vocal"
        sh(f'"{{SEP_BIN}}" "{{step3_karaoke}}" -m "{{m_der}}" --output_dir "{{d4}}" --output_format WAV {{sep_flags}}')
        raw4 = pick_clean_vocal_stem(d4, ["noreverb", "dry", "no_reverb", "no reverb", "no_echo", "no echo", "vocals"], exclude_keywords=["reverb", "echo", "no dry", "no_dry", "other", "instrumental"])
        assert raw4, "MSST Step 4 dereverb missing!"
        step4_noreverb = f"{{work}}/step4_noreverb.wav"
        shutil.copy2(raw4, step4_noreverb)
        log(f"OK Step 4: {{os.path.basename(raw4)}} -> step4_noreverb.wav")

        # Step 5: Denoise / Debleed (on step4_noreverb.wav -> step5_dry.wav)
        _CURRENT_STAGE = "2e/6 MSST 5/5: denoise/debleed lead vocal"
        sh(f'"{{SEP_BIN}}" "{{step4_noreverb}}" -m "{{m_den}}" --output_dir "{{d5}}" --output_format WAV {{sep_flags}}')
        raw5 = pick_clean_vocal_stem(d5, ["dry", "vocals", "no_noise", "no noise", "clean"], exclude_keywords=["noise", "bleed", "no dry", "no_dry", "other", "instrumental"])
        assert raw5, "MSST Step 5 denoise/debleed missing!"
        step5_dry = f"{{work}}/step5_dry.wav"
        shutil.copy2(raw5, step5_dry)
        log(f"OK Step 5: {{os.path.basename(raw5)}} -> step5_dry.wav")

        if extra_dereverb:
            _CURRENT_STAGE = "2f/6 MSST 5B: extra dereverb-echo"
            sh(f'"{{SEP_BIN}}" "{{step5_dry}}" -m "{{m_ext}}" --output_dir "{{d6}}" --output_format WAV {{sep_flags}}')
            raw6 = pick_clean_vocal_stem(d6, ["dry", "noreverb", "no_reverb", "no_echo", "vocals"], exclude_keywords=["reverb", "echo", "no dry", "no_dry", "other", "instrumental", "noise"])
            assert raw6, "MSST Step 5B extra dereverb missing!"
            shutil.copy2(raw6, step5_dry)
            log(f"OK Step 5B extra dereverb: {{os.path.basename(raw6)}} -> step5_dry.wav")

        if extract_dry_only:
            _CURRENT_STAGE = "3/3 encode 4 MSST original vocal stages"
            stage_files = [
                (step2_vocals, f"{{base_tag}}_step2_vocals.mp3"),
                (step3_karaoke, f"{{base_tag}}_step3_karaoke_lead.mp3"),
                (step4_noreverb, f"{{base_tag}}_step4_noreverb.mp3"),
                (step5_dry, f"{{base_tag}}_step5_dry.mp3"),
            ]
            manifest = []
            for src_w, out_fn in stage_files:
                sh(f'ffmpeg -y -hide_banner -v warning -i "{{src_w}}" -b:a 320k "{{OUT_DIR}}/{{out_fn}}"')
                manifest.append(out_fn)
            pathlib.Path("/content/cover_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            elapsed = time.time() - t0
            log(f"EXTRACT_DRY_ONLY DONE in {{elapsed:.1f}}s! Outputs: {{manifest}}")
            pathlib.Path(DONE_FILE).write_text("OK", encoding="utf-8")
            return

        # 3. Install/Reuse Applio & run RVC
        _CURRENT_STAGE = "3a/6 install/reuse Applio"
        REPO = "/content/Applio"
        VENV = "/content/applio_env"
        PY = f"{{VENV}}/bin/python"
        if not os.path.exists(REPO):
            sh(f"git clone --depth 1 https://github.com/IAHispano/Applio.git {{REPO}}")
        # Permanent 1-line upstream zero-drift fix (HuBERT Conv7 stride=320 -> force 20ms even-frame splits!)
        _pp = pathlib.Path(REPO) / "rvc" / "infer" / "pipeline.py"
        if _pp.exists():
            _ptxt = _pp.read_text(encoding="utf-8")
            _old_chunk = "t = t // self.window * self.window"
            _new_chunk = "t = t // (self.window * 2) * (self.window * 2)  # zero-drift 320-sample HuBERT fix"
            if _new_chunk not in _ptxt and _old_chunk in _ptxt:
                _pp.write_text(_ptxt.replace(_old_chunk, _new_chunk, 1), encoding="utf-8")
                log("✅ Patched Applio pipeline.py: 320-sample even-frame zero-drift fix applied!")
        if not os.path.exists(PY):
            if not shutil.which("uv"):
                sh("pip install --no-cache-dir -q uv")
            sh(f"uv venv {{VENV}} --python 3.11 --seed")
            uv_bin = shutil.which("uv")
            if uv_bin:
                r_uv = sh(
                    f'{{uv_bin}} pip install --python {{PY}} --no-cache -q -r {{REPO}}/requirements.txt '
                    f'--extra-index-url https://download.pytorch.org/whl/cu126 --index-strategy unsafe-best-match',
                    check=False,
                )
                if r_uv.returncode != 0:
                    log("uv pip install failed, falling back to pip...")
                    sh(f"{{VENV}}/bin/pip install --no-cache-dir -q -r {{REPO}}/requirements.txt --extra-index-url https://download.pytorch.org/whl/cu126")
            else:
                sh(f"{{VENV}}/bin/pip install --no-cache-dir -q -r {{REPO}}/requirements.txt --extra-index-url https://download.pytorch.org/whl/cu126")

        env_app = os.environ.copy()
        env_app["MPLBACKEND"] = "Agg"
        help_out = sh(f'"{{PY}}" core.py infer --help', cwd=REPO, env=env_app, check=False).stdout
        use_hyphen = "--index-rate" in help_out

        _CURRENT_STAGE = "3b/6 Applio prerequisites"
        if use_hyphen:
            sh(f'"{{PY}}" core.py prerequisites --models --no-exe', cwd=REPO, env=env_app, check=False)
        else:
            sh(f'"{{PY}}" core.py prerequisites --models True --exe False', cwd=REPO, env=env_app, check=False)

        m_local_dir = f"{{REPO}}/logs/current_model"
        if os.path.exists(m_local_dir):
            shutil.rmtree(m_local_dir)
        os.makedirs(m_local_dir, exist_ok=True)
        pth_local = f"{{m_local_dir}}/{{os.path.basename(pth_src)}}"
        shutil.copy2(pth_src, pth_local)
        idx_local = ""
        if idx_src:
            idx_local = f"{{m_local_dir}}/{{os.path.basename(idx_src)}}"
            shutil.copy2(idx_src, idx_local)

        in_rvc = f"{{REPO}}/assets/audios/step5_dry.wav"
        out_rvc = f"{{REPO}}/assets/audios/rvc_vocal.wav"
        os.makedirs(os.path.dirname(in_rvc), exist_ok=True)
        shutil.copy2(step5_dry, in_rvc)

        eff_idx_rate = index_rate if idx_local else 0.0
        sep = "-" if use_hyphen else "_"
        _CURRENT_STAGE = f"3c/6 RVC infer (f0={{f0_method}}, pitch={{pitch}}, vol_env={{vol_env}}, idx={{eff_idx_rate}}, protect={{protect}})"
        cmd_infer = (
            f'"{{PY}}" core.py infer '
            f'--pitch {{pitch}} '
            f'--index{{sep}}rate {{eff_idx_rate}} '
            f'--volume{{sep}}envelope {{vol_env}} '
            f'--protect {{protect}} '
            f'--f0{{sep}}method {{f0_method}} '
            f'--input{{sep}}path "{{in_rvc}}" '
            f'--output{{sep}}path "{{out_rvc}}" '
            f'--pth{{sep}}path "{{pth_local}}" '
            f'--index{{sep}}path "{{idx_local}}" '
            f'--export{{sep}}format WAV '
            f'--embedder{{sep}}model contentvec'
        )
        if paired:
            rev = sh("git rev-parse HEAD", cwd=REPO, check=False).stdout.strip()
            log(f"Applio commit={{rev}}, preset={{preset}}, gain target={{vocal_target_rms}}")
        sh(cmd_infer, cwd=REPO, env=env_app)
        assert os.path.exists(out_rvc) and os.path.getsize(out_rvc) > 100000, "RVC vocal output missing!"
        log(f"OK Stage 3 RVC done: {{os.path.getsize(out_rvc)/1024/1024:.2f}} MB")

        # 3d. Automatic 5-point 0ms drift verification + optional surgical octave-halving/dropout CREPE patch
        try:
            import math as _m, numpy as _np, soundfile as _sf
            def _load_44k_arith(_p):
                _ch = int(sh(f'ffprobe -v error -select_streams a:0 -show_entries stream=channels -of default=nw=1:nk=1 "{{_p}}"', check=False).stdout.strip() or "1")
                _raw = subprocess.check_output(["ffmpeg", "-hide_banner", "-v", "error", "-i", _p, "-ar", "44100", "-ac", str(_ch), "-f", "f32le", "-"])
                _a = _np.frombuffer(_raw, dtype=_np.float32).copy()
                return _a if _ch == 1 else 0.5 * (_a.reshape(-1, _ch)[:, 0] + _a.reshape(-1, _ch)[:, 1])

            _dry44 = _load_44k_arith(step5_dry)
            _rvc44 = _load_44k_arith(out_rvc)
            _nn = min(len(_dry44), len(_rvc44))
            _dur = _nn / 44100.0
            _drift = {{}}
            for _fr in (0.12, 0.32, 0.52, 0.72, 0.90):
                _tc = int(_dur * _fr)
                if _tc < 3 or _tc + 3 > _dur:
                    continue
                _a = _dry44[(_tc - 2) * 44100 : (_tc + 2) * 44100]
                _b = _rvc44[(_tc - 2) * 44100 : (_tc + 2) * 44100]
                _nf = len(_a) // 441
                _ea = _np.maximum(-55.0, 10.0 * _np.log10(_np.mean(_a[:_nf * 441].reshape(_nf, 441) ** 2, axis=1) + 1e-12))
                _eb = _np.maximum(-55.0, 10.0 * _np.log10(_np.mean(_b[:_nf * 441].reshape(_nf, 441) ** 2, axis=1) + 1e-12))
                if _np.std(_ea) >= 1.0 and _np.std(_eb) >= 1.0:
                    _offs = list(range(-8, 9))
                    _cs = [float(_np.corrcoef(_ea[10:-10], _eb[10 + _j : len(_eb) - 10 + _j])[0, 1]) for _j in _offs]
                    _bi = int(_np.argmax(_cs))
                    _drift[f"{{_tc}}s"] = (_offs[_bi] * 10, round(_cs[_bi], 3))
            log(f"🎯 DRIFT VERIFY (expect 0ms): {{_drift}}")

            if auto_patch_crepe and f0_method == "rmvpe":
                _CURRENT_STAGE = "3d/6 AutoPatch: CREPE pass for octave-halving/dropout surgery"
                _out_crp = f"{{REPO}}/assets/audios/rvc_vocal_crepe.wav"
                _cmd_crp = (
                    f'"{{PY}}" core.py infer '
                    f'--pitch {{pitch}} --index{{sep}}rate {{eff_idx_rate}} --volume{{sep}}envelope {{vol_env}} '
                    f'--protect {{protect}} --f0{{sep}}method crepe '
                    f'--input{{sep}}path "{{in_rvc}}" --output{{sep}}path "{{_out_crp}}" '
                    f'--pth{{sep}}path "{{pth_local}}" --index{{sep}}path "{{idx_local}}" '
                    f'--export{{sep}}format WAV --embedder{{sep}}model contentvec'
                )
                sh(_cmd_crp, cwd=REPO, env=env_app)
                _crp44 = _load_44k_arith(_out_crp)
                _n3 = min(len(_dry44), len(_rvc44), len(_crp44))
                _d, _r, _c = _dry44[:_n3], _rvc44[:_n3], _crp44[:_n3]
                _hop, _win = 2205, 4410
                _nf = (_n3 - _win) // _hop
                _ed = _np.zeros(_nf, dtype=_np.float32)
                _er = _np.zeros(_nf, dtype=_np.float32)
                _ec = _np.zeros(_nf, dtype=_np.float32)
                _bad = _np.zeros(_nf, dtype=bool)
                _rsn = {{}}
                for _i in range(_nf):
                    _s = _i * _hop
                    _ed[_i] = 10.0 * _m.log10(float(_np.mean(_d[_s:_s + _win] ** 2)) + 1e-12)
                    _er[_i] = 10.0 * _m.log10(float(_np.mean(_r[_s:_s + _win] ** 2)) + 1e-12)
                    _ec[_i] = 10.0 * _m.log10(float(_np.mean(_c[_s:_s + _win] ** 2)) + 1e-12)
                _act = _ed > -28.0
                _md = float(_np.median(_er[_act] - _ed[_act])) if _np.any(_act) else 0.0
                def _f0ac(_frm):
                    _f = _frm - _np.mean(_frm)
                    if float(_np.dot(_f, _f)) < 1e-6:
                        return 0.0, 0.0
                    _sz = 1 << int(_m.ceil(_m.log2(len(_f) * 2)))
                    _ac = _np.fft.irfft(_np.abs(_np.fft.rfft(_f, _sz)) ** 2, _sz)[:len(_f)]
                    _ac /= (_ac[0] + 1e-12)
                    _lo, _hi = 49, 294  # 150-900 Hz @ 44.1kHz
                    _ix = int(_np.argmax(_ac[_lo:_hi]))
                    return 44100.0 / (_lo + _ix), float(_ac[_lo + _ix])
                for _i in range(_nf):
                    if _ed[_i] < -26.0:
                        continue
                    _drop = (_er[_i] - _ed[_i]) - _md
                    if _drop < -10.5 and (_ec[_i] - _er[_i]) > 6.5:
                        _bad[_i] = True
                        _rsn[_i] = f"dropout({{_drop:.1f}}dB)"
                        continue
                    _s = _i * _hop
                    _fd, _pd = _f0ac(_d[_s:_s + _win])
                    if _pd > 0.65 and _fd > 360.0:
                        _fr, _pr = _f0ac(_r[_s:_s + _win])
                        _fc, _pc = _f0ac(_c[_s:_s + _win])
                        if _pr > 0.55 and _pc > 0.55 and abs(_fr - 0.5 * _fd) / (0.5 * _fd) < 0.12 and abs(_fc - _fd) / _fd < 0.12:
                            _bad[_i] = True
                            _rsn[_i] = f"octave_half({{_fd:.0f}}->{{_fr:.0f}}Hz)"
                _spans = []
                _i = 0
                while _i < _nf:
                    if _bad[_i]:
                        _j = _i
                        while _j < _nf and _bad[_j]:
                            _j += 1
                        if (_j - _i) >= 2:
                            _spans.append((_i, _j - 1, _rsn.get(_i, "defect")))
                        _i = _j
                    else:
                        _i += 1
                _merged = []
                for _a, _b, _t in _spans:
                    if _merged and (_a - _merged[-1][1]) * 0.05 < 3.0:
                        _merged[-1] = (_merged[-1][0], _b, _merged[-1][2] + "+" + _t)
                    else:
                        _merged.append((_a, _b, _t))
                if _merged:
                    _out_p = _r.copy()
                    _fn = int(0.10 * 44100)
                    _plog = []
                    for _a, _b, _t in _merged:
                        _llo, _rhi = max(1, _a - 80), min(_nf - 2, _b + 80)
                        _cl = _llo + int(_np.argmin(_np.maximum(_er[_llo:_a + 1], _ec[_llo:_a + 1])))
                        for _k in range(_a, _llo - 1, -1):
                            if max(_er[_k], _ec[_k]) < -45.0:
                                _cl = _k
                                break
                        _cr = _b + int(_np.argmin(_np.maximum(_er[_b:_rhi + 1], _ec[_b:_rhi + 1])))
                        for _k in range(_b, _rhi + 1):
                            if max(_er[_k], _ec[_k]) < -45.0:
                                _cr = _k
                                break
                        _sl, _sr = _cl * _hop, min(_n3, _cr * _hop + _win)
                        if _sr - _sl > 2 * _fn:
                            _win_c = 0.5 - 0.5 * _np.cos(_np.linspace(0.0, _np.pi, _fn, dtype=_np.float32))
                            _seg = _c[_sl:_sr]
                            _out_p[_sl:_sl + _fn] = _out_p[_sl:_sl + _fn] * (1.0 - _win_c) + _seg[:_fn] * _win_c
                            _out_p[_sl + _fn:_sr - _fn] = _seg[_fn:-_fn]
                            _out_p[_sr - _fn:_sr] = _out_p[_sr - _fn:_sr] * (1.0 - _win_c[::-1]) + _seg[-_fn:] * _win_c[::-1]
                            _plog.append(f"{{_sl/44100:.2f}}s..{{_sr/44100:.2f}}s ({{_t}})")
                    _sf.write(out_rvc, _out_p, 44100, subtype="FLOAT")
                    log(f"✨ AutoPatch applied {{len(_plog)}} surgical CREPE span(s): {{_plog}}")
                else:
                    log("✨ AutoPatch: 0 defects detected — keeping 100% pure RMVPE!")
        except Exception as _de:
            log(f"⚠️ drift/autopatch check note: {{_de}}")

        # 4. Holy Grail Linear Active-RMS Gain Compensation + Exact Stereo 3-Track Mix + Zero-Clip Listening MP3
        _CURRENT_STAGE = "4/6 linear active-RMS gain match + stereo 3-track aggregation + noclip mp3"
        raw_wav = f"{{OUT_DIR}}/{{base_tag}}_mix_raw.wav"
        raw_mp3 = f"{{OUT_DIR}}/{{base_tag}}_mix_raw.mp3"
        noclip_mp3 = f"{{OUT_DIR}}/{{base_tag}}_mix_noclip.mp3"
        voc_mp3 = f"{{OUT_DIR}}/{{base_tag}}_rvc_vocal.mp3"

        vocal_gain_db = 0.0
        try:
            import math, numpy as np, soundfile as sf
            _vd, _ = sf.read(out_rvc, dtype="float32")
            if _vd.ndim > 1:
                _vd = np.mean(_vd, axis=1)
            _mask = np.abs(_vd) > 0.015
            _act_rms = float(np.sqrt(np.mean(_vd[_mask] ** 2))) if int(np.sum(_mask)) > 1000 else float(np.sqrt(np.mean(_vd ** 2)))
            _act_db = 20.0 * math.log10(_act_rms + 1e-12)
            if vol_env < 0.95 and vocal_target_rms < 0.0:
                vocal_gain_db = round(min(4.5, max(0.0, vocal_target_rms - _act_db)), 2)
            log(f"RVC vocal active_rms={{_act_db:.2f}} dBFS (vol_env={{vol_env}}, target={{vocal_target_rms:.2f}}) -> linear gain={{vocal_gain_db:+.2f}} dB")
        except Exception as _e:
            log(f"⚠️ active RMS calc skipped: {{_e}}")

        v_gain_fx = f"volume={{vocal_gain_db:+.2f}}dB," if abs(vocal_gain_db) >= 0.05 else ""
        if step3_harmony and os.path.exists(step3_harmony):
            sh(
                f'ffmpeg -y -hide_banner -v warning '
                f'-i "{{out_rvc}}" -i "{{step1_other}}" -i "{{step3_harmony}}" '
                f'-filter_complex "[0:a]aresample=44100,{{v_gain_fx}}pan=stereo|c0=c0|c1=c0[v];[1:a]aresample=44100[i];[2:a]aresample=44100[h];[v][i][h]amix=inputs=3:duration=longest:normalize=0" '
                f'-ar 44100 -ac 2 -c:a pcm_f32le "{{raw_wav}}"'
            )
        else:
            sh(
                f'ffmpeg -y -hide_banner -v warning '
                f'-i "{{out_rvc}}" -i "{{step1_other}}" '
                f'-filter_complex "[0:a]aresample=44100,{{v_gain_fx}}pan=stereo|c0=c0|c1=c0[v];[1:a]aresample=44100[i];[v][i]amix=inputs=2:duration=longest:normalize=0" '
                f'-ar 44100 -ac 2 -c:a pcm_f32le "{{raw_wav}}"'
            )

        probe = sh(
            f'ffprobe -v error -show_entries format=duration,size:stream=codec_name,sample_rate,channels -of default=nw=1 "{{raw_wav}}"',
            check=False,
        ).stdout.strip()
        log("FFPROBE raw_wav:\\n" + probe)

        _peak = 1.0
        try:
            import math, numpy as np, soundfile as sf
            _mix_data, _ = sf.read(raw_wav, dtype="float32")
            _peak = float(np.max(np.abs(_mix_data)))
            _peak_db = 20.0 * math.log10(_peak + 1e-12)
            _clipped = int(np.sum(np.abs(_mix_data) > 1.0))
            log(f"Raw 3-track stereo peak={{_peak_db:+.2f}} dBFS, samples_over_0dBFS={{_clipped}}")
        except Exception:
            pass

        v_af = f'-af "volume={{vocal_gain_db:+.2f}}dB"' if abs(vocal_gain_db) >= 0.05 else ""
        # Zero-coloration uniform linear peak scaling to -1.0 dBFS (NO limiter, NO 219-sample delay, NO dynamic crushing!)
        import math as _m2
        _scale_db = round(min(0.0, -1.0 - 20.0 * _m2.log10(max(_peak, 1e-6))), 2)
        _noclip_af = f'-af "volume={{_scale_db:.2f}}dB"' if _scale_db < -0.05 else ""
        sh(f'ffmpeg -y -hide_banner -v warning -i "{{raw_wav}}" -b:a 320k "{{raw_mp3}}"')
        sh(f'ffmpeg -y -hide_banner -v warning -i "{{raw_wav}}" {{_noclip_af}} -b:a 320k "{{noclip_mp3}}"')
        sh(f'ffmpeg -y -hide_banner -v warning -i "{{out_rvc}}" {{v_af}} -b:a 320k "{{voc_mp3}}"')
        orig_dry_mp3 = f"{{OUT_DIR}}/{{base_tag}}_orig_dry_vocal.mp3"
        sh(f'ffmpeg -y -hide_banner -v warning -i "{{step5_dry}}" -b:a 320k "{{orig_dry_mp3}}"')

        manifest = [f"{{base_tag}}_mix_noclip.mp3", f"{{base_tag}}_mix_raw.mp3", f"{{base_tag}}_rvc_vocal.mp3", f"{{base_tag}}_orig_dry_vocal.mp3"]
        if download_wav:
            manifest.append(f"{{base_tag}}_mix_raw.wav")

        if keep_stems:
            _CURRENT_STAGE = "5/6 pack FLAC stems"
            sh(f'ffmpeg -y -hide_banner -v warning -i "{{step1_other}}" "{{OUT_DIR}}/{{base_tag}}_stem_inst.flac"')
            sh(f'ffmpeg -y -hide_banner -v warning -i "{{out_rvc}}" {{v_af}} "{{OUT_DIR}}/{{base_tag}}_stem_rvc_vocal.flac"')
            sh(f'ffmpeg -y -hide_banner -v warning -i "{{step5_dry}}" "{{OUT_DIR}}/{{base_tag}}_stem_orig_dry.flac"')
            manifest.extend([f"{{base_tag}}_stem_inst.flac", f"{{base_tag}}_stem_rvc_vocal.flac", f"{{base_tag}}_stem_orig_dry.flac"])
            if step3_harmony and os.path.exists(step3_harmony):
                sh(f'ffmpeg -y -hide_banner -v warning -i "{{step3_harmony}}" "{{OUT_DIR}}/{{base_tag}}_stem_harmony.flac"')
                manifest.append(f"{{base_tag}}_stem_harmony.flac")

        pathlib.Path("/content/cover_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        elapsed = time.time() - t0
        log(f"ALL DONE in {{elapsed:.1f}}s! Outputs: {{manifest}}")
        pathlib.Path(DONE_FILE).write_text("OK", encoding="utf-8")
    except Exception:
        err_txt = traceback.format_exc()
        log("FATAL ERROR:\\n" + err_txt)
        pathlib.Path(DONE_FILE).write_text("FAIL", encoding="utf-8")
    finally:
        _STOP_HB.set()


if __name__ == "__main__":
    main()
'''


def main():
    global CFG_STUDIO
    ap = argparse.ArgumentParser(description="Zero-click Cloud MSST 5-Step + 0ms Zero-Drift Applio RVC Cover Workflow")
    ap.add_argument("--config", default=None, help="Optional path to studio_config.json")
    ap.add_argument("--song", required=True, help="Local audio file path OR 'drive:<filename>' under <drive_root>/MSST/input/")
    ap.add_argument("--model", default="", help="Model folder name under models_dir or Drive RVC/models/")
    ap.add_argument("--model-dir", default="", help="Direct local folder containing .pth (and optional .index), bypasses models_dir/Drive")
    ap.add_argument("--extract-dry-only", action="store_true", help="Only extract MSST original vocal stages (step2..step5_dry), skip RVC")
    ap.add_argument("--preset", default="huaguan", choices=["huaguan", "hybrid", "legacy", "beta5e_pair", "sota2026"], help="huaguan (default: 100%% complementary inst_v1e 5-step + zero-drift), hybrid, legacy, beta5e_pair, sota2026")
    ap.add_argument("--pitch", type=int, default=0, help="Pitch shift in semitones (default 0)")
    ap.add_argument("--f0-method", default="rmvpe", choices=["rmvpe", "crepe", "fcpe", "crepe-tiny"], help="F0 extractor (default rmvpe; pair with --auto-patch-crepe for extreme 700Hz+ songs)")
    ap.add_argument("--auto-patch-crepe", action="store_true", help="Run secondary CREPE pass and surgically crossfade ONLY proven RMVPE octave-halving or >10.5dB dropout spans at quiet valleys")
    ap.add_argument("--index-rate", type=float, default=0.45, help="Index rate when .index exists (default 0.45; auto 0.0 for .pth-only models)")
    ap.add_argument("--volume-envelope", type=float, default=0.25, help="Volume envelope / rms_mix_rate (default 0.25 = classic RVC sweet spot)")
    ap.add_argument("--protect", type=float, default=0.33, help="Protect voiceless consonants when .index exists (default 0.33)")
    ap.add_argument("--vocal-target-rms", type=float, default=None, help="Active RMS target (default -12.15; disabled=0 for huaguan and beta5e_pair)")
    ap.add_argument("--extra-dereverb", action="store_true", help="Optional Step 5B dereverb-echo_mel_band_roformer for heavy-reverb songs")
    ap.add_argument("--gpu", default=None, help="Colab GPU type: T4 (recommended reliable default) or L4")
    ap.add_argument("--session", default="cover_studio", help="Colab session name")
    ap.add_argument("--out-dir", default="", help="Local output directory (default <output_dir>/<base_tag>)")
    ap.add_argument("--remote", default=None, help="rclone remote name (default from config or 'gdrive')")
    ap.add_argument("--drive-root", default=None, help="Google Drive root folder (default from config or 'AI_Voice_Studio')")
    ap.add_argument("--keep-stems", action="store_true", help="Also download FLAC stems (and build local 32-bit float WAV if ffmpeg exists)")
    ap.add_argument("--download-wav", action="store_true", help="Download full 32-bit float WAV directly from Colab")
    ap.add_argument("--keep-alive", action="store_true", help="Keep warm Colab GPU session alive for batching next song")
    ap.add_argument("--no-drive-sync", action="store_true", help="Skip syncing outputs back to Google Drive (local-only mode)")
    args = ap.parse_args()

    CFG_STUDIO = load_studio_config(args.config)
    ca.set_colab_exe(CFG_STUDIO["colab_exe"])
    gpu = (args.gpu or CFG_STUDIO["default_gpu"] or "T4").upper()
    remote = args.remote or CFG_STUDIO["rclone_remote"]
    drive_root = (args.drive_root or CFG_STUDIO["drive_root"]).strip("/")
    local_ffmpeg = CFG_STUDIO["ffmpeg_exe"]

    paired = args.preset in ("huaguan", "beta5e_pair")
    if args.vocal_target_rms is None:
        args.vocal_target_rms = 0.0 if paired else -12.15

    song_path = resolve_song(args.song, remote, drive_root)
    if not args.extract_dry_only and not (args.model or args.model_dir):
        ap.error("--model (or --model-dir) is required unless --extract-dry-only is set")

    model_label = args.model or (pathlib.Path(args.model_dir).name if args.model_dir else "msst_orig")
    model_files = [] if args.extract_dry_only else ensure_model_cached(
        args.model, args.model_dir, remote, drive_root, allow_drive=not args.no_drive_sync
    )
    song_slug = safe_slug(song_path.stem)
    model_slug = "msst_orig" if args.extract_dry_only else safe_slug(model_label)
    base_tag = f"{song_slug}_{model_slug}"
    if paired:
        eff_idx = args.index_rate if any(p.suffix.lower() == ".index" for p in model_files) else 0.0
        base_tag += f"_{args.preset}_{args.f0_method}_v{args.volume_envelope:g}_i{eff_idx:g}"
        if args.auto_patch_crepe:
            base_tag += "_autopatch"
    out_dir = pathlib.Path(args.out_dir) if args.out_dir else (pathlib.Path(CFG_STUDIO["output_dir"]) / base_tag)
    out_dir.mkdir(parents=True, exist_ok=True)
    drive_dest = f"{remote}:{drive_root}/RVC/output/{base_tag}"

    remote_song = f"/content/in_song{song_path.suffix.lower()}"
    remote_model_dir = f"/content/models/{model_slug}"

    print(f"🎵 Song:  {song_path.name} ({song_path.stat().st_size/1024/1024:.2f} MB)", flush=True)
    print(f"🎤 Mode:  {'MSST original dry vocal extraction' if args.extract_dry_only else f'{model_label} -> {[p.name for p in model_files]}'}", flush=True)
    print(f"⚡ GPU:   {gpu} (session={args.session})", flush=True)
    print(f"📂 Out:   {out_dir}", flush=True)

    try:
        ensure_session(args.session, gpu)
    except Exception as _gpu_err:
        if gpu == "L4":
            print(f"⚠️ L4 unavailable ({_gpu_err}), cleaning any orphan GPU & falling back to T4...", flush=True)
            _rs = subprocess.run([ca.COLAB_EXE, "sessions"], capture_output=True, text=True, timeout=25)
            for _ln in _rs.stdout.splitlines():
                if "[?]" in _ln:
                    _ep = _ln.split()[1]
                    print(f"🧹 Stopping orphan {_ep}...", flush=True)
                    subprocess.run([ca.COLAB_EXE, "stop", "-s", _ep], timeout=45)
            ensure_session(args.session, "T4")
        else:
            raise

    downloaded_ok = False
    try:
        _exec_short(args.session, f"import os; os.makedirs({remote_model_dir!r}, exist_ok=True); print('DIR_OK')", timeout=30)
        upload_chunked(args.session, song_path, remote_song, "song")
        for idx, mf in enumerate(model_files):
            upload_chunked(args.session, mf, f"{remote_model_dir}/{mf.name}", f"m{idx}")

        worker_cfg = {
            "remote_song": remote_song,
            "remote_model_dir": remote_model_dir,
            "base_tag": base_tag,
            "preset": args.preset,
            "pitch": args.pitch,
            "f0_method": args.f0_method,
            "index_rate": args.index_rate,
            "volume_envelope": args.volume_envelope,
            "protect": args.protect,
            "vocal_target_rms": args.vocal_target_rms,
            "extra_dereverb": args.extra_dereverb,
            "auto_patch_crepe": args.auto_patch_crepe,
            "keep_stems": args.keep_stems,
            "download_wav": args.download_wav,
            "extract_dry_only": args.extract_dry_only,
        }
        worker_code = build_worker_code(worker_cfg)
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
            tf.write(worker_code)
            worker_local = tf.name
        try:
            colab_cmd(["upload", "-s", args.session, worker_local, "/content/cover_worker.py"], timeout=45, retries=6)
        finally:
            if os.path.exists(worker_local):
                os.remove(worker_local)

        print("✅ Zero-click bridge ready! Clearing previous run state & launching detached 5-step MSST + RVC worker...", flush=True)
        _exec_short(
            args.session,
            "import os\nfor p in ('/content/cover_job.log', '/content/cover_job.done', '/content/cover_manifest.json', '/content/cover_nohup.log'):\n"
            "    if os.path.exists(p): os.remove(p)\nprint('CLEAN_OK')",
            timeout=30,
        )
        launch_code = (
            "import os, subprocess, time\n"
            "if not os.path.exists('/content/cover_job.log'):\n"
            "    subprocess.Popen(['nohup', 'python3', '-u', '/content/cover_worker.py'], "
            "stdout=open('/content/cover_nohup.log', 'w'), stderr=subprocess.STDOUT, start_new_session=True)\n"
            "    print('LAUNCHED_OK')\n"
            "time.sleep(3)\n"
            "print('HAS_LOG:', os.path.exists('/content/cover_job.log'))\n"
        )
        launched = False
        for att in range(1, 5):
            try:
                out_l = _exec_short(args.session, launch_code, timeout=45)
                print(f"🚀 Worker launch attempt {att}: {out_l.strip()}", flush=True)
                if "HAS_LOG: True" in out_l or "LAUNCHED_OK" in out_l:
                    launched = True
                    break
            except Exception as e:
                print(f"⚠️ Launch attempt {att} failed: {e}", flush=True)
                time.sleep(4)
        assert launched, "Failed to launch detached cover_worker.py on Colab!"

        done_status = None
        last_ping = time.time()
        for i in range(120):
            done_txt = http_download_text(args.session, "/content/cover_job.done")
            if done_txt is not None:
                done_status = done_txt.strip()
                print(f"📌 Remote DONE status: {done_status}", flush=True)
                break
            if not session_alive(args.session):
                print("⚠️ Session disappeared on server!", flush=True)
                break
            if time.time() - last_ping >= 120:
                try:
                    _exec_short(args.session, "import time; print('KEEPALIVE', int(time.time()))", timeout=30)
                    print("💓 Keepalive exec ping OK", flush=True)
                except Exception as e:
                    print(f"⚠️ Keepalive ping warning: {e}", flush=True)
                last_ping = time.time()
            log_txt = http_download_text(args.session, "/content/cover_job.log")
            if log_txt:
                tail = log_txt.strip().splitlines()[-3:]
                print(f"  [poll {i + 1}] " + " | ".join(tail), flush=True)
            time.sleep(20)

        log_txt = http_download_text(args.session, "/content/cover_job.log")
        if log_txt:
            (out_dir / "cover_job.log").write_text(log_txt, encoding="utf-8")

        if done_status == "OK":
            manifest_txt = http_download_text(args.session, "/content/cover_manifest.json")
            files_to_pull = json.loads(manifest_txt) if manifest_txt else [f"{base_tag}_mix_raw.mp3", f"{base_tag}_rvc_vocal.mp3"]
            files_to_pull.sort(key=lambda x: (0 if x.endswith(".mp3") else 1, x))
            for fn in files_to_pull:
                dst = out_dir / fn
                pulled = False
                for att in range(1, 6):
                    try:
                        r_dl = subprocess.run(
                            [ca.COLAB_EXE, "download", "-s", args.session, f"/content/cover_out/{fn}", str(dst)],
                            capture_output=True, text=True, timeout=420,
                        )
                        if r_dl.returncode == 0 and dst.exists() and dst.stat().st_size > 1000:
                            pulled = True
                            break
                        print(f"  ⚠️ download retry {att}/5 for {fn}: rc={r_dl.returncode}", flush=True)
                    except subprocess.TimeoutExpired:
                        print(f"  ⚠️ download timeout (420s) retry {att}/5 for {fn}...", flush=True)
                    time.sleep(3)
                if not pulled:
                    raise RuntimeError(f"Failed to download {fn} after 5 attempts")
                print(f"🎉 DOWNLOADED: {dst} ({dst.stat().st_size/1024/1024:.2f} MB)", flush=True)

            ff_ok = shutil.which(local_ffmpeg) or (os.path.exists(local_ffmpeg) and local_ffmpeg)
            if args.keep_stems and not args.download_wav and ff_ok:
                v_stem = out_dir / f"{base_tag}_stem_rvc_vocal.flac"
                i_stem = out_dir / f"{base_tag}_stem_inst.flac"
                h_stem = out_dir / f"{base_tag}_stem_harmony.flac"
                local_wav = out_dir / f"{base_tag}_mix_raw.wav"
                if v_stem.exists() and i_stem.exists():
                    if h_stem.exists():
                        cmd_ff = [
                            str(ff_ok), "-y", "-hide_banner", "-v", "warning",
                            "-i", str(v_stem), "-i", str(i_stem), "-i", str(h_stem),
                            "-filter_complex", "[0:a]aresample=44100,pan=stereo|c0=c0|c1=c0[v];[1:a]aresample=44100[i];[2:a]aresample=44100[h];[v][i][h]amix=inputs=3:duration=longest:normalize=0",
                            "-ar", "44100", "-ac", "2", "-c:a", "pcm_f32le", str(local_wav),
                        ]
                    else:
                        cmd_ff = [
                            str(ff_ok), "-y", "-hide_banner", "-v", "warning",
                            "-i", str(v_stem), "-i", str(i_stem),
                            "-filter_complex", "[0:a]aresample=44100,pan=stereo|c0=c0|c1=c0[v];[1:a]aresample=44100[i];[v][i]amix=inputs=2:duration=longest:normalize=0",
                            "-ar", "44100", "-ac", "2", "-c:a", "pcm_f32le", str(local_wav),
                        ]
                    subprocess.run(cmd_ff, check=True)
                    print(f"✨ Built local 32-bit float WAV: {local_wav} ({local_wav.stat().st_size/1024/1024:.2f} MB)", flush=True)

            downloaded_ok = True
        else:
            if log_txt:
                print("=== REMOTE LOG TAIL ===\n" + log_txt[-2500:], flush=True)
            raise RuntimeError(f"Cover job failed (status={done_status})")
    finally:
        if args.keep_alive:
            print(f"🔥 Keeping warm session '{args.session}' alive for next song (remember to stop when finished!).", flush=True)
        else:
            print(f"🛑 Stopping '{args.session}' to protect Compute Units...", flush=True)
            try:
                colab_cmd(["stop", "-s", args.session], timeout=45, retries=3)
            except Exception as e:
                print(f"⚠️ stop warning: {e}", flush=True)
            subprocess.run([ca.COLAB_EXE, "sessions"])
            subprocess.run([ca.COLAB_EXE, "usage"])

    if downloaded_ok and not args.no_drive_sync:
        rclone_ok = shutil.which(CFG_STUDIO["rclone_exe"]) or os.path.exists(CFG_STUDIO["rclone_exe"])
        if rclone_ok and os.path.exists(CFG_STUDIO["rclone_conf"]):
            print(f"☁️ Syncing {out_dir} -> {drive_dest} via local rclone bridge...", flush=True)
            r = run_rclone(["copy", str(out_dir), drive_dest, "--transfers", "2"], timeout=600, check=False)
            print(f"☁️ Drive sync rc={r.returncode}", flush=True)
            if r.returncode != 0:
                print(r.stderr[-800:], flush=True)
        else:
            print("ℹ️ rclone not configured; skipping optional Google Drive upload (outputs saved locally).", flush=True)


if __name__ == "__main__":
    main()
