#!/usr/bin/env python3
"""
Zero-Click Cloud GPT-SoVITS v2ProPlus TTS Workflow (Google Colab GPU + Optional Local rclone Bridge)

Supports two ways to pick a voice:
  1. Named preset in `characters.json` (`--char <name>`)
  2. Direct paths (`--gpt <ckpt> --sovits <pth> --ref-audio <wav> --ref-text <text> --ref-lang <lang>`)

Examples:
  python -u scripts/cloud_tts.py --char example_char --text "你好呀！" --lang 中文 --out demo.wav --gpu T4
  python -u scripts/cloud_tts.py --gpt ./gsv_models/char.ckpt --sovits ./gsv_models/char.pth --ref-audio ./refs/ref.wav --ref-text "参考台词" --ref-lang 中文 --text "要说的话" --no-drive-sync
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import _colab_async as ca
from _colab_async import _exec_short, colab_cmd, ensure_session
from _studio_config import REPO_ROOT, build_proxy_env, load_studio_config

CFG_STUDIO = load_studio_config()


def run_rclone(args: list[str], timeout: int = 300, check: bool = True):
    rclone_exe = CFG_STUDIO["rclone_exe"]
    rclone_conf = CFG_STUDIO["rclone_conf"]
    if not (shutil.which(rclone_exe) or os.path.exists(rclone_exe)) or not os.path.exists(rclone_conf):
        raise RuntimeError(
            "rclone is not installed or rclone.conf is missing. "
            "On Cloud AGY with the `gdrive` plugin, download weights/ref audio with `gdrive readonly download` and run with `--gpt ... --sovits ... --ref-audio ... --ref-text ... --no-drive-sync`; "
            "otherwise run `rclone config`."
        )
    win_flags = ["--multi-thread-streams", "0", "--local-no-preallocate", "--local-no-sparse"] if sys.platform == "win32" else []
    cmd = [rclone_exe] + args + ["--config", rclone_conf] + win_flags + ["--contimeout", "10s", "--timeout", "120s"]
    print(f"☁️ rclone {' '.join(args)}", flush=True)
    r = subprocess.run(cmd, env=build_proxy_env(CFG_STUDIO), capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise RuntimeError(f"rclone failed ({r.returncode}):\n{r.stderr[-1000:]}")
    return r


def load_characters(char_file: str | None) -> tuple[dict, dict]:
    candidates = []
    if char_file:
        candidates.append(pathlib.Path(os.path.expanduser(char_file)))
    candidates.extend([
        pathlib.Path.cwd() / "characters.json",
        REPO_ROOT / "characters.json",
    ])
    chars = {}
    for p in candidates:
        if p.exists() and p.is_file():
            chars = json.loads(p.read_text(encoding="utf-8"))
            break
    aliases = {}
    for k, v in chars.items():
        aliases[k.lower()] = k
        aliases[k] = k
        for al in v.get("aliases", []):
            aliases[str(al).lower()] = k
            aliases[str(al)] = k
    return chars, aliases


def ensure_gsv_asset(rel_path: str, remote: str, drive_root: str, allow_drive: bool) -> pathlib.Path:
    direct = pathlib.Path(os.path.expanduser(rel_path))
    if direct.exists() and direct.is_file():
        return direct
    rel_norm = rel_path.replace("\\", "/").lstrip("/")
    for prefix, base in (("refs/", pathlib.Path(CFG_STUDIO["gsv_refs_dir"])), ("参考/", pathlib.Path(CFG_STUDIO["gsv_refs_dir"]))):
        if rel_norm.startswith(prefix):
            cand = base / rel_norm[len(prefix):]
            if cand.exists() and cand.stat().st_size > 0:
                print(f"♻️ Using local ref audio: {cand}", flush=True)
                return cand
    dst = pathlib.Path(CFG_STUDIO["gsv_models_dir"]) / rel_norm
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size > 0:
        print(f"♻️ Using cached GSV asset: {dst}", flush=True)
        return dst
    if not allow_drive:
        raise FileNotFoundError(f"GSV asset not found locally: {rel_path} (checked {direct} & {dst})")
    print(f"☁️ Pulling GSV asset from Drive: {rel_norm}", flush=True)
    run_rclone(["copyto", f"{remote}:{drive_root}/GPT-SoVITS/{rel_norm}", str(dst)], timeout=600)
    assert dst.exists() and dst.stat().st_size > 0, f"Failed to pull GSV asset: {rel_norm}"
    return dst


def upload_chunked(session: str, local_path: pathlib.Path, remote_path: str, tag: str, chunk_mb: int = 15):
    data = local_path.read_bytes()
    md5_local = hashlib.md5(data).hexdigest()
    chk_existing = _exec_short(
        session,
        f'import hashlib, os\np={remote_path!r}\n'
        f'print("ALREADY_MATCH" if (os.path.exists(p) and hashlib.md5(open(p,"rb").read()).hexdigest()=={md5_local!r}) else "NEED")',
        timeout=30,
    )
    if "ALREADY_MATCH" in chk_existing:
        print(f"♻️ Remote already has {local_path.name} (md5={md5_local[:8]}), skipping upload!", flush=True)
        return

    size_mb = len(data) / 1024 / 1024
    chunk_size = chunk_mb * 1024 * 1024
    _exec_short(session, f"import os; os.makedirs(os.path.dirname({remote_path!r}), exist_ok=True); print('OK')", timeout=30)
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
            colab_cmd(["upload", "-s", session, lp, f"/content/up_tts_{tag}_{idx:03d}"], timeout=300, retries=6)
            if (idx + 1) % 3 == 0 or (idx + 1) == len(chunks):
                print(f"  ✓ chunk {idx + 1}/{len(chunks)}", flush=True)
        finally:
            if os.path.exists(lp):
                os.remove(lp)

    merge_code = f'''import glob, hashlib, os
os.makedirs(os.path.dirname({remote_path!r}), exist_ok=True)
parts = sorted(glob.glob("/content/up_tts_{tag}_*"))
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
        r = subprocess.run([ca.COLAB_EXE, "download", "-s", session, remote_path, lp], capture_output=True, text=True, timeout=30)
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


def build_remote_script(cfg: dict) -> str:
    payload_b64 = base64.b64encode(json.dumps(cfg, ensure_ascii=False).encode("utf-8")).decode("ascii")
    return f'''import base64
import glob
import json
import os
import pathlib
import shutil
import subprocess
import threading
import time
import traceback

CFG = json.loads(base64.b64decode("{payload_b64}").decode("utf-8"))
LOG_FILE = "/content/tts_job.log"
DONE_FILE = "/content/tts_job.done"
_STAGE = "init"
_STOP_HB = threading.Event()


def log(msg):
    line = f"[{{time.strftime('%H:%M:%S')}}] {{msg}}"
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\\n")
    except Exception:
        pass


def _hb():
    t0 = time.time()
    while not _STOP_HB.wait(15.0):
        log(f"[heartbeat +{{int(time.time()-t0)}}s] stage={{_STAGE}}")


def sh(cmd, cwd=None, check=True, env=None):
    log(f">>> {{cmd}}")
    r = subprocess.run(cmd, shell=True, cwd=cwd, env=env, capture_output=True, text=True)
    if r.returncode != 0:
        if r.stdout:
            log("STDOUT: " + r.stdout[-800:])
        if r.stderr:
            log("STDERR: " + r.stderr[-1200:])
        if check:
            raise RuntimeError(f"Command failed ({{r.returncode}}): {{cmd}}")
    return r


def main():
    global _STAGE
    t0 = time.time()
    hb = threading.Thread(target=_hb, daemon=True)
    hb.start()
    try:
        for p in (LOG_FILE, DONE_FILE):
            if os.path.exists(p):
                os.remove(p)

        _STAGE = "1/4 system deps"
        if not shutil.which("aria2c"):
            sh("apt-get update -qq && apt-get install -y -qq ffmpeg libsox-dev cmake unzip aria2 > /dev/null")

        _STAGE = "2/4 setup GPT-SoVITS venv"
        REPO = "/content/GPT-SoVITS"
        VENV = "/content/gsv_env"
        PY = f"{{VENV}}/bin/python"
        if not os.path.exists(REPO):
            sh(f"git clone --depth 1 https://github.com/RVC-Boss/GPT-SoVITS.git {{REPO}}")
        if not os.path.exists(PY):
            if not shutil.which("uv"):
                sh("pip install --no-cache-dir -q uv")
            sh(f"uv venv {{VENV}} --python 3.10 --seed")
            sh(f"uv pip install --python {{PY}} torch torchaudio --index-url https://download.pytorch.org/whl/cu126")
            sh(f"uv pip install --python {{PY}} torchcodec --index-url https://download.pytorch.org/whl/cu126", check=False)
            extra_req = os.path.join(REPO, "extra-req.txt")
            if os.path.exists(extra_req):
                sh(f"uv pip install --python {{PY}} -r {{extra_req}} --no-deps")
            req_src = os.path.join(REPO, "requirements.txt")
            req_clean = os.path.join(REPO, "requirements_colab_clean.txt")
            with open(req_src, encoding="utf-8") as f:
                lines = [ln for ln in f if not ln.strip().startswith("--no-binary")]
            with open(req_clean, "w", encoding="utf-8") as f:
                f.writelines(lines)
            if sh(f"uv pip install --python {{PY}} -r {{req_clean}} --index-strategy unsafe-best-match", check=False).returncode != 0:
                sh(f"{{VENV}}/bin/pip install -q -r {{req_clean}}")
            sh(f"uv pip install --python {{PY}} 'gradio==4.44.1' 'gradio_client==1.3.0' 'huggingface-hub<1.0' resampy")

        _STAGE = "3/4 pretrained base models"
        BASE_URL = "https://huggingface.co/XXXXRT/GPT-SoVITS-Pretrained/resolve/main"
        def fetch_zip(fn):
            p = f"/content/{{fn}}"
            if not os.path.exists(p):
                sh(f'aria2c -x 16 -s 16 -k 1M -c --console-log-level=warn -d /content -o "{{fn}}" "{{BASE_URL}}/{{fn}}"')
            return p

        if not os.path.exists(f"{{REPO}}/GPT_SoVITS/pretrained_models/v2Pro/s2Gv2ProPlus.pth"):
            zp = fetch_zip("pretrained_models.zip")
            sh(f'unzip -q -o "{{zp}}" -d "{{REPO}}/GPT_SoVITS"')
            os.remove(zp)
        if not os.path.exists(f"{{REPO}}/GPT_SoVITS/text/G2PWModel"):
            zp = fetch_zip("G2PWModel.zip")
            sh(f'unzip -q -o "{{zp}}" -d "{{REPO}}/GPT_SoVITS/text"')
            os.remove(zp)

        py_prefix = subprocess.check_output([PY, "-c", "import sys; print(sys.prefix)"], text=True).strip()
        jtalk_dir = subprocess.check_output([PY, "-c", "import os, pyopenjtalk; print(os.path.dirname(pyopenjtalk.__file__))"], text=True).strip()
        if not os.path.exists(os.path.join(py_prefix, "nltk_data")):
            zp = fetch_zip("nltk_data.zip")
            sh(f'unzip -q -o "{{zp}}" -d "{{py_prefix}}"')
            os.remove(zp)
        if not glob.glob(os.path.join(jtalk_dir, "open_jtalk_dic_utf_8*")):
            tp = fetch_zip("open_jtalk_dic_utf_8-1.11.tar.gz")
            sh(f'tar -xzf "{{tp}}" -C "{{jtalk_dir}}"')
            os.remove(tp)

        _STAGE = "4/4 synthesize TTS"
        work_dir = "/content/tts_job_io"
        os.makedirs(work_dir, exist_ok=True)
        raw_wav = f"/content/{{CFG['out_name']}}"
        job_json = os.path.join(work_dir, "job.json")
        pathlib.Path(job_json).write_text(json.dumps({{
            "gpt_path": CFG["remote_gpt"],
            "sovits_path": CFG["remote_sovits"],
            "ref_audio": CFG["remote_ref"],
            "ref_text": CFG["ref_text"],
            "ref_lang": CFG["ref_lang"],
            "text": CFG["text"],
            "target_lang": CFG["target_lang"],
            "raw_wav": raw_wav,
        }}, ensure_ascii=False), encoding="utf-8")

        runner_py = os.path.join(work_dir, "run_infer.py")
        runner_lines = [
            "import json, os, sys, soundfile as sf",
            'os.environ["language"] = "zh_CN"',
            'os.environ["is_half"] = "True"',
            'os.environ["version"] = "v2ProPlus"',
            'sys.argv = ["inference_webui.py", "zh_CN"]',
            'job = json.load(open("/content/tts_job_io/job.json", encoding="utf-8"))',
            "from GPT_SoVITS import inference_webui as iw",
            'iw.change_gpt_weights(gpt_path=job["gpt_path"])',
            'gen_s = iw.change_sovits_weights(sovits_path=job["sovits_path"])',
            'if hasattr(gen_s, "__iter__"):',
            "    for _ in gen_s:",
            "        pass",
            'ref_lang_key = iw.i18n(job["ref_lang"])',
            'tgt_lang_key = iw.i18n(job["target_lang"])',
            "if ref_lang_key not in iw.dict_language:",
            '    ref_lang_key = job["ref_lang"]',
            "if tgt_lang_key not in iw.dict_language:",
            '    tgt_lang_key = job["target_lang"]',
            "res_list = list(iw.get_tts_wav(",
            '    ref_wav_path=job["ref_audio"],',
            '    prompt_text=job["ref_text"],',
            "    prompt_language=ref_lang_key,",
            '    text=job["text"],',
            "    text_language=tgt_lang_key,",
            "    top_k=15,",
            "    top_p=1.0,",
            "    temperature=1.0,",
            "))",
            "sr, audio = res_list[-1]",
            'sf.write(job["raw_wav"], audio, sr)',
            'print(f"SYNTH OK: sr={{sr}}, samples={{len(audio)}}, sec={{len(audio)/sr:.2f}}s")',
        ]
        pathlib.Path(runner_py).write_text("\\n".join(runner_lines) + "\\n", encoding="utf-8")

        env = os.environ.copy()
        env["PYTHONPATH"] = f"{{REPO}}:{{REPO}}/GPT_SoVITS"
        env["MPLBACKEND"] = "Agg"
        env["is_half"] = "True"
        env["version"] = "v2ProPlus"
        env["language"] = "zh_CN"

        res = sh(f'"{{PY}}" "{{runner_py}}"', cwd=REPO, env=env)
        log(res.stdout[-500:])
        assert os.path.exists(raw_wav) and os.path.getsize(raw_wav) > 1000, "Output wav missing or empty!"
        log(f"ALL DONE in {{time.time()-t0:.1f}}s! Size={{os.path.getsize(raw_wav)/1024:.1f}} KB")
        pathlib.Path(DONE_FILE).write_text("OK", encoding="utf-8")
    except Exception:
        log("FATAL ERROR:\\n" + traceback.format_exc())
        pathlib.Path(DONE_FILE).write_text("FAIL", encoding="utf-8")
    finally:
        _STOP_HB.set()


if __name__ == "__main__":
    main()
'''


def main():
    global CFG_STUDIO
    parser = argparse.ArgumentParser(description="Zero-click Cloud GPT-SoVITS v2ProPlus TTS -> Local & Optional Google Drive")
    parser.add_argument("--config", default=None, help="Optional path to studio_config.json")
    parser.add_argument("--characters-file", default=None, help="Optional path to characters.json")
    parser.add_argument("--char", default="", help="Character preset key/alias from characters.json")
    parser.add_argument("--gpt", default="", help="Direct path (or Drive GPT-SoVITS/ relative path) to GPT .ckpt")
    parser.add_argument("--sovits", default="", help="Direct path (or Drive GPT-SoVITS/ relative path) to SoVITS .pth")
    parser.add_argument("--text", required=True, help="Target line to synthesize")
    parser.add_argument("--lang", default="中文", choices=["中文", "英文", "日文", "中英混合", "日英混合", "多语种混合"])
    parser.add_argument("--out", default="tts_output.wav", help="Output filename (e.g. line_01.wav)")
    parser.add_argument("--out-dir", default="", help="Local output directory (default <output_dir>/tts_out)")
    parser.add_argument("--ref-audio", default=None, help="Reference audio path (local or Drive GPT-SoVITS/ relative)")
    parser.add_argument("--ref-text", default=None, help="Exact transcript of reference audio")
    parser.add_argument("--ref-lang", default=None, choices=["中文", "英文", "日文"], help="Language of reference audio")
    parser.add_argument("--remote", default=None, help="rclone remote name (default from config or 'gdrive')")
    parser.add_argument("--drive-root", default=None, help="Google Drive root folder (default from config or 'AI_Voice_Studio')")
    parser.add_argument("--session", default="tts_studio_t4", help="Colab session name")
    parser.add_argument("--gpu", default="T4", help="GPU type (T4 recommended for TTS)")
    parser.add_argument("--keep-alive", action="store_true", help="Keep warm Colab GPU alive for batching multiple lines")
    parser.add_argument("--no-drive-sync", action="store_true", help="Skip syncing output back to Google Drive")
    args = parser.parse_args()

    CFG_STUDIO = load_studio_config(args.config)
    ca.set_colab_exe(CFG_STUDIO["colab_exe"])
    remote = args.remote or CFG_STUDIO["rclone_remote"]
    drive_root = (args.drive_root or CFG_STUDIO["drive_root"]).strip("/")

    gpt_arg, sovits_arg = args.gpt, args.sovits
    default_ref_audio, default_ref_text, default_ref_lang = None, None, None
    char_key = "custom"

    if args.char:
        chars, aliases = load_characters(args.characters_file)
        char_key = aliases.get(args.char.lower(), aliases.get(args.char, ""))
        if not char_key:
            raise SystemExit(
                f"Character '{args.char}' not found in characters.json (available: {sorted(chars.keys())}). "
                "Copy characters.example.json -> characters.json or pass --gpt/--sovits/--ref-audio directly."
            )
        c = chars[char_key]
        gpt_arg = gpt_arg or c["gpt"]
        sovits_arg = sovits_arg or c["sovits"]
        ref_key = "ref_ja" if args.lang in ("日文", "日英混合") else "ref_zh"
        if ref_key in c:
            default_ref_audio, default_ref_text, default_ref_lang = c[ref_key]

    ref_audio_arg = args.ref_audio or default_ref_audio
    ref_text_val = args.ref_text or default_ref_text
    ref_lang_val = args.ref_lang or default_ref_lang or "中文"
    if not (gpt_arg and sovits_arg and ref_audio_arg and ref_text_val):
        parser.error("Provide --char (from characters.json) OR all of --gpt, --sovits, --ref-audio, --ref-text")

    allow_drive = not args.no_drive_sync
    local_gpt = ensure_gsv_asset(gpt_arg, remote, drive_root, allow_drive)
    local_sovits = ensure_gsv_asset(sovits_arg, remote, drive_root, allow_drive)
    local_ref = ensure_gsv_asset(ref_audio_arg, remote, drive_root, allow_drive)

    out_name = args.out if args.out.lower().endswith(".wav") else args.out + ".wav"
    out_dir = pathlib.Path(args.out_dir) if args.out_dir else (pathlib.Path(CFG_STUDIO["output_dir"]) / "tts_out")
    out_dir.mkdir(parents=True, exist_ok=True)
    local_out = out_dir / out_name

    remote_gpt = f"/content/gsv_assets/{char_key}_gpt{local_gpt.suffix}"
    remote_sovits = f"/content/gsv_assets/{char_key}_sovits{local_sovits.suffix}"
    remote_ref = f"/content/gsv_assets/{char_key}_ref{local_ref.suffix}"

    ensure_session(args.session, args.gpu)
    downloaded_ok = False
    try:
        upload_chunked(args.session, local_gpt, remote_gpt, "gpt")
        upload_chunked(args.session, local_sovits, remote_sovits, "sovits")
        upload_chunked(args.session, local_ref, remote_ref, "ref")

        job_cfg = {
            "remote_gpt": remote_gpt,
            "remote_sovits": remote_sovits,
            "remote_ref": remote_ref,
            "ref_text": ref_text_val,
            "ref_lang": ref_lang_val,
            "text": args.text,
            "target_lang": args.lang,
            "out_name": out_name,
        }
        worker_code = build_remote_script(job_cfg)
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as tf:
            tf.write(worker_code)
            lp = tf.name
        try:
            colab_cmd(["upload", "-s", args.session, lp, "/content/tts_worker.py"], timeout=45, retries=6)
        finally:
            if os.path.exists(lp):
                os.remove(lp)

        _exec_short(
            args.session,
            "import os\nfor p in ('/content/tts_job.log', '/content/tts_job.done', '/content/tts_nohup.log'):\n"
            "    if os.path.exists(p): os.remove(p)\nprint('CLEAN_OK')",
            timeout=30,
        )
        launch_code = (
            "import os, subprocess, time\n"
            "if not os.path.exists('/content/tts_job.log'):\n"
            "    subprocess.Popen(['nohup', 'python3', '-u', '/content/tts_worker.py'], "
            "stdout=open('/content/tts_nohup.log', 'w'), stderr=subprocess.STDOUT, start_new_session=True)\n"
            "    print('LAUNCHED_OK')\n"
            "time.sleep(3)\n"
            "print('HAS_LOG:', os.path.exists('/content/tts_job.log'))\n"
        )
        launched = False
        for att in range(1, 5):
            try:
                out_l = _exec_short(args.session, launch_code, timeout=45)
                print(f"🚀 TTS worker launch attempt {att}: {out_l.strip()}", flush=True)
                if "HAS_LOG: True" in out_l or "LAUNCHED_OK" in out_l:
                    launched = True
                    break
            except Exception as e:
                print(f"⚠️ Launch attempt {att} failed: {e}", flush=True)
                time.sleep(4)
        assert launched, "Failed to launch detached tts_worker.py"

        done_status = None
        last_ping = time.time()
        for i in range(90):
            done_txt = http_download_text(args.session, "/content/tts_job.done")
            if done_txt is not None:
                done_status = done_txt.strip()
                print(f"📌 Remote TTS DONE status: {done_status}", flush=True)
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
            log_txt = http_download_text(args.session, "/content/tts_job.log")
            if log_txt:
                tail = log_txt.strip().splitlines()[-3:]
                print(f"  [poll {i + 1}] " + " | ".join(tail), flush=True)
            time.sleep(15)

        log_txt = http_download_text(args.session, "/content/tts_job.log")
        if log_txt:
            (out_dir / f"{pathlib.Path(out_name).stem}.log").write_text(log_txt, encoding="utf-8")

        if done_status == "OK":
            pulled = False
            for att in range(1, 6):
                try:
                    r_dl = subprocess.run(
                        [ca.COLAB_EXE, "download", "-s", args.session, f"/content/{out_name}", str(local_out)],
                        capture_output=True, text=True, timeout=300,
                    )
                    if r_dl.returncode == 0 and local_out.exists() and local_out.stat().st_size > 1000:
                        pulled = True
                        break
                except subprocess.TimeoutExpired:
                    print(f"  ⚠️ download timeout retry {att}/5...", flush=True)
                time.sleep(3)
            if not pulled:
                raise RuntimeError(f"Failed to download {out_name}")
            print(f"🎉 DOWNLOADED: {local_out} ({local_out.stat().st_size/1024:.1f} KB)", flush=True)
            downloaded_ok = True
        else:
            if log_txt:
                print("=== REMOTE LOG TAIL ===\n" + log_txt[-2000:], flush=True)
            raise RuntimeError(f"TTS job failed (status={done_status})")
    finally:
        if args.keep_alive:
            print(f"🔥 Keeping warm session '{args.session}' alive for next line.", flush=True)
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
            remote_out = f"{remote}:{drive_root}/GPT-SoVITS/output/{out_name}"
            r = run_rclone(["copyto", str(local_out), remote_out], timeout=300, check=False)
            print(f"☁️ Drive sync rc={r.returncode} -> {remote_out}", flush=True)
        else:
            print("ℹ️ rclone not configured; skipping optional Google Drive upload.", flush=True)


if __name__ == "__main__":
    main()
