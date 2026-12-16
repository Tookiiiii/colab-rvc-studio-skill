---
name: msst-rvc-cover
description: Battle-tested Google Colab GPU workflow for J-Rock / anime (BanG Dream!) MSST 5-step vocal extraction, 0ms zero-drift Applio RVC v2 AI covers, raw 3-track stereo mixing, and GPT-SoVITS v2ProPlus cloud character TTS. Zero-click local bridge (no rclone inside Colab, no drivemount popups), complete specialized-case decision rules, measured T4/L4 timings, and verified pitfalls.
---

# Colab MSST + RVC Studio (`msst-rvc-cover`)

> **Cold-Start Rule for Any Agent**: Do NOT improvise model chains, do NOT add post-processing EQ/reverb/limiters, do NOT install or run `rclone` inside Colab, and do NOT use `colab drivemount`. Run `python scripts/check_env.py` once to verify setup, then follow Section 1 (Shortest Path) verbatim unless the song hits one of the specialized cases in Section 4.

---

## 1. Quick-Start & Shortest Path (冷启动 30 秒最短路径)

### Pre-Flight (30 seconds before touching GPU)
1. **Locate the repo root** containing `scripts/cloud_cover.py` & `scripts/cloud_tts.py` (or check `studio_config.json` / `COLAB_STUDIO_CONFIG`). Run `python scripts/check_env.py` on a fresh machine to verify `colab`, `ffmpeg`, optional `rclone`, proxy, and model directories.
2. **Verify input audio & duration** with `ffprobe` (avoid BlueStacks stripped `ffmpeg` on Windows) so Live vs Studio masters are never mixed up.
3. **Choose GPU**:
   - **`--gpu T4` (Recommended Default)**: Instant boot (`~15–25s`), lowest cost (`~1.17 CU/hr`, also works on free Colab T4).
   - **`--gpu L4` (Colab Pro optional)**: ~2× faster separation/inference (`~1.9–2.7 CU/hr`) when available; automatically cleans `[?]` orphan GPUs and falls back to `T4` if congested.
4. **Pick model cleanly**:
   - Prefer clean **48 kHz `.pth`-only** models when available (fast ~55 MB upload, bright vocal presence, zero boost needed).
   - If using a **40 kHz `.pth + .index`** model, keep `--index-rate 0.45` and warn the user if `.index` is `150–210 MB` (adds ~7–10 min upload on slow proxies).

### Copy-Pasteable Shortest-Path Commands

```bash
# 0) First-time environment & cloud-bridge check
python scripts/check_env.py

# 1) STANDARD DAILY COVER (90% of songs — huaguan 5-step + 0ms drift patch + vol_env=0.25 + auto-stop GPU)
python -u scripts/cloud_cover.py \
  --song "path/to/song.mp3" \
  --model YourVoiceModel --gpu T4

#    Local-only mode (no Google Drive / no rclone required!):
python -u scripts/cloud_cover.py \
  --song "path/to/song.mp3" \
  --model-dir "./models/YourVoiceModel" --no-drive-sync --gpu T4

# 2) EXTREME 700Hz+ ROCK BELTS / HIGH-VIBRATO SONGS
#    Adds surgical --auto-patch-crepe (keeps 95%+ pure rmvpe, replaces ONLY proven octave-halving/dropout valleys)
python -u scripts/cloud_cover.py \
  --song "path/to/hard_rock_song.flac" \
  --model YourVoiceModel --auto-patch-crepe --gpu T4

# 3) MULTI-SONG BATCH ON ONE WARM VM (saves ~6-8 min/song — pass --keep-alive on 1..N-1, omit on final song!)
python -u scripts/cloud_cover.py --song "song1.mp3" --model YourVoiceModel --gpu T4 --session cover_batch --keep-alive
python -u scripts/cloud_cover.py --song "song2.mp3" --model YourVoiceModel --gpu T4 --session cover_batch --keep-alive
python -u scripts/cloud_cover.py --song "song3.mp3" --model YourVoiceModel --gpu T4 --session cover_batch

# 4) DIAGNOSE MSST vs RVC ONLY (skips RVC, exports step2..step5_dry original vocals)
python -u scripts/cloud_cover.py \
  --song "path/to/song.flac" --extract-dry-only --gpu T4

# 5) CLOUD CHARACTER TTS (GPT-SoVITS v2ProPlus — always T4; configured in characters.json or passed directly)
python -u scripts/cloud_tts.py \
  --char example_char --text "你好呀，今天也一起加油吧！" --lang 中文 --out line_01.wav --gpu T4

# 6) LOCAL RAW 3-TRACK MIX (when stems are already local — 2 seconds, zero Colab cost)
# Windows PowerShell:
#   & "<SKILL_DIR>/scripts/mix_cover_raw.ps1" -LeadVocal rvc.wav -Instrumental inst.wav -Harmony harm.wav -Output mix_raw.wav
# macOS / Linux:
#   bash "<SKILL_DIR>/scripts/mix_cover_raw.sh" rvc.wav inst.wav harm.wav mix_raw.wav
```

---

## 2. End-to-End Local ↔ Colab Architecture (零弹窗本机桥全链路)

```text
[Local PC (Windows / macOS / Linux)]                       [Google Colab Ephemeral GPU VM]
  1. Model cache: <models_dir>/<model>/                      (NEVER install/run rclone here!)
     (optional: pull once via local rclone + system proxy)
  2. Resolve song (local path OR drive:<filename>)
  3. ensure_session(T4/L4; L4 fail -> sweep [?] -> T4)
  4. Chunked 15 MB MD5-verified `colab upload`  ──────────►  /content/in_song.* & /content/models/<m>/
     (warm VM with matching MD5 skips upload!)
  5. Clear stale cover_job.* & launch detached nohup ─────►  /content/cover_worker.py:
                                                               [1] pip `audio-separator[gpu]` (sys PyTorch)
                                                               [2] 5-Step MSST (`--preset huaguan`, norm=1.0)
                                                               [3] `uv` Applio Py3.11 venv (`unsafe-best-match`)
                                                                   + 1-line `0 ms` zero-drift patch on pipeline.py
                                                                   + RVC `rmvpe` (+ optional `--auto-patch-crepe`)
                                                                   + 5-point 10ms drift verification log
                                                               [4] Stereo 3-track f32le mix + linear -1.0dBFS MP3
  6. Poll `/content/cover_job.done` & `.log` every 20s
     + lightweight `colab exec` keepalive every 120s
       (beats Colab's 22-minute idle-kernel reaper!)
  7. Pull MP3s FIRST (420s timeout, 5 retries)  ◄──────────  /content/cover_out/*
     (optional `--keep-stems` FLACs pulled second)
  8. `finally`: ALWAYS `colab stop -s <session>`
     (unless `--keep-alive`), print sessions + usage
  9. Optional local `rclone copy` -> <remote>:<drive_root>/RVC/output/<base_tag>
```

**Why this architecture is rock-solid**:
- Installing or running `rclone` inside Colab triggers Google's abuse monitor and kills the VM within `55–75s`.
- `colab drivemount` forces manual browser OAuth popups on every ephemeral VM and frequently stalls.
- Local `rclone` (with automatic Windows registry / `HTTPS_PROXY` detection) + chunked MD5 `colab upload` eliminates both failure modes completely.

---

## 3. The Golden Cover Method (最正确的炼歌法则 · 严禁魔改)

### Stage A · Fixed 5-Step MSST Pipeline (`--preset huaguan`, Never Skip Step 5)
Always pass `--mdxc_batch_size 4 --mdxc_overlap 4 --use_autocast --normalization 1.0` (WAV output), rename each selected stem cleanly (`step1_other.wav` → `step5_dry.wav`) so `_(vocals)_` never collides, extract stem tags strictly via regex `_\(([^)]+)\)_`, and apply `pick_clean_vocal_stem()` RMS guard on Steps 4–5:

1. **Steps 1–2 (Single-Pass Complementary Inst + Vocals)**: `melband_roformer_inst_v1e.ckpt` on original song → keep **BOTH** complementary `other` (`step1_other.wav`) and `vocals` (`step2_vocals.wav`). Zero spectral hole/overlap and 2× faster than two separate models.
2. **Step 3 (Lead vs Backing Harmony)**: **MUST keep** `mel_band_roformer_karaoke_aufr33_viperx_sdr_10.1956.ckpt` on `step2_vocals.wav` → lead `step3_karaoke.wav` + backing harmony `step3_vocals_other.wav`.
3. **Step 4 (Dereverb)**: `dereverb_mel_band_roformer_anvuew_sdr_19.1729.ckpt` on `step3_karaoke.wav` → tag `noreverb` (`step4_noreverb.wav`).
4. **Step 5 (Denoise — NEVER SKIP)**: `denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt` on `step4_noreverb.wav` → tag `dry` (`step5_dry.wav`).
5. **Diagnostic Export**: Always export `<base>_orig_dry_vocal.mp3` (`step5_dry.wav`) so MSST vs RVC troubleshooting never requires re-separating.

### Stage B · Zero-Drift Applio RVC Inference (`0 ms` Patch + Classic `vol_env=0.25`)
1. **Mandatory 1-Line `0 ms` Zero-Drift Patch (automatic in `cloud_cover.py`)**:
   - Upstream `Applio/rvc/infer/pipeline.py` (L508) and classic `RVC-WebUI` (L372) split ~38s chunks at `t = t // self.window * self.window` (`160` samples = `10 ms`). Because HuBERT/ContentVec's 7-layer CNN has stride `320` (`20 ms`) and upsamples `2×` to an **always-even** frame count, every odd-frame chunk silently drops **exact `10.000 ms`**, drifting `20–50 ms` early by 4–5 min (causing psychoacoustic "pasted-on / out-of-pocket" desync!).
   - Patching L508 to **`t = t // (self.window * 2) * (self.window * 2)`** forces even-frame `20 ms` splits and guarantees **`0, 0, 0, 0, 0 ms`** drift (auto-verified at 5 checkpoints in `cover_job.log`).
2. **Golden RVC Parameters**:
   - `--f0-method rmvpe` (best character timbre, vibrato, and natural phrasing)
   - `--volume-envelope 0.25` (classic RVC WebUI sweet spot: matches original loudness naturally, zero quiet-verse hollowness/dropouts, zero high-note vocoder grit)
   - `--protect 0.33` + `--index-rate 0.45` (auto `0.0` when no `.index` exists)

### Stage C · Strict Zero-Post 3-Track Stereo Addition + Pure Linear Peak Scaling
- **NEVER add EQ, reverb, `aecho`, noise gates, vocal compression, or limiters (`alimiter`)**! Multi-stage DSP hollows out quiet verses, while `0 ms` drift + `vol_env=0.25` blends naturally into stereo backing with zero DSP.
- **Exact Mix Graph**:
  ```text
  [0:a]aresample=44100,pan=stereo|c0=c0|c1=c0[v];
  [1:a]aresample=44100[i];
  [2:a]aresample=44100[h];
  [v][i][h]amix=inputs=3:duration=longest:normalize=0  ->  44100 Hz, stereo, pcm_f32le (*_mix_raw.wav)
  ```
- **Deliverable Listening File (`*_mix_noclip.mp3`)**: Uniform linear peak scaling to `-1.0 dBFS` (`_scale_db = min(0.0, -1.0 - peak_db)`), eliminating digital clipping (`+4.2–4.5 dB` on commercial rock masters) with **0 sample latency and 0 tonal coloration**.

---

## 4. Specialized Cases Playbook (特化情况决策手册)

| Scenario | Exact Solution | What NOT to Do |
| :--- | :--- | :--- |
| **Case 1 · Extreme `700 Hz+` rock belts / octave-halving / choking** | Add **`--auto-patch-crepe`**. Runs secondary `crepe` pass (`+65–85s` on T4) and crossfades `crepe` (100ms raised-cosine at `<-45 dBFS` valleys) ONLY over proven octave-halving (`fr ≈ 0.5*fd`) or `>10.5 dB` dropout spans. Keeps 95%+ pure `rmvpe`. Optional bonus: `--pitch -2` + local `ffmpeg` `-af "rubberband=pitch=0.89089872"` on `inst` + `harmony` (requires `--keep-stems`). | Do NOT run full-song `crepe` (adds throat rasp). Do NOT pass `hybrid[...]` (crashes Applio CLI at `pipeline.py` L307 with `UnboundLocalError`). |
| **Case 2 · 40 kHz `.index` models or deep cross-timbre songs** | Keep **`--index-rate 0.45 --volume-envelope 0.25 --protect 0.33`** (or `vol_env 0.35–0.45` under `--preset hybrid`). Warn user if `.index` is `150–210 MB` (~7–10 min upload on slow proxies); batch with `--keep-alive`. | NEVER set `index_rate 0.75–0.90` (causes slurred Japanese consonants). NEVER set `vol_env 0.0` (`-7.43 dB` crush) or `1.0` (quiet-verse `-9.3 dB` dropout & high-note grit). |
| **Case 3 · Ultra-dense modern rock where `inst_v1e` leaks drums/guitars** | Switch to **`--preset hybrid`** (`bs_roformer_instrumental_resurrection_unwa` + `bs_roformer_vocals_revive_v2_unwa` + classic `aufr33_viperx` + `anvuew` + `aufr33`). Adds ~3–4 min on T4. | NEVER use `--preset sota2026` (`frazer_becruily` leaks J-Rock center choruses into RVC robotic pitch glitches). |
| **Case 4 · Heavy live/studio reverb** | Add **`--extra-dereverb`** (Step 5B `dereverb-echo_mel_band_roformer_sdr_13.4843_v2.ckpt` with RMS guard). | Never trust bare filename tags on dereverb/debleed models without RMS comparison. |
| **Case 5 · Tuning RVC params or diagnosing MSST vs RVC** | Run `--extract-dry-only` first OR reuse already-downloaded `*_stem_orig_dry.flac` / `*_orig_dry_vocal.mp3` (~30–40s per RVC trial on warm VM). | Never re-run full 5-step MSST just to sweep RVC parameters. |
| **Case 6 · Multiple versions of a song (Live vs Studio)** | Run `ffprobe` first to check exact duration/codec/bitrate. | Never assume two files with similar names share the same master. |
| **Case 7 · Cloud Character TTS (`cloud_tts.py`)** | Always pass **`--gpu T4`**. Configure character presets in `characters.json` (copy from `characters.example.json`) OR pass `--gpt`, `--sovits`, `--ref-audio`, `--ref-text` directly. Batch lines with `--keep-alive` on `1..N-1`. | Never use L4 for TTS; never omit reference audio & exact reference transcript. |

---

## 5. Measured Wall-Clock & Compute-Unit (CU) Budget Table

Measured from real 4:00–5:35 J-Rock songs over a ~350–500 KB/s proxy:

| Stage (4–5.5 min song) | Colab **T4** (~1.17 CU/hr, instant boot) | Colab **L4** (~1.9–2.7 CU/hr, may congest) | Warm VM (`--keep-alive`) |
| :--- | :--- | :--- | :--- |
| GPU Allocation | `~15–25 s` | `~20 s` (up to `6 min` timeout → auto T4 fallback) | `0 s` |
| Upload song (`10–35 MB`) | `~20–90 s` | same | `0 s` if MD5 matches |
| Upload 48k `.pth`-only (`~55 MB`) | `~1.5–2.5 min` (4 chunks) | same | `0 s` (MD5 skip) |
| Upload 40k `.pth + 200 MB .index` | `~7–10 min` (18 chunks @ 350 KB/s!) | same | `0 s` (MD5 skip) |
| Cold env install (`audio-sep` + `uv` Applio) | `~2.2–2.8 min` | `~1.5–2.2 min` | `0 s` |
| MSST 5-Step `--preset huaguan` (Song 1 cold) | `~8.0–8.5 min` (incl. ~2 GB model pull) | `~3.5–4.5 min` | — |
| MSST 5-Step `--preset huaguan` (Song 2..N cached) | `~5.5–7.3 min` | `~2.5–3.5 min` | same |
| RVC `rmvpe` | `~50–75 s` (1st) / `~29–38 s` (warm) | `~25–35 s` (1st) / `~18–25 s` (warm) | `~29–38 s` (T4) / `~20 s` (L4) |
| Optional `--auto-patch-crepe` pass | `+65–85 s` | `+35–45 s` | same |
| Mix + `0 ms` check + pull 4 MP3s + `stop` | `~1.5–2.5 min` (`+2–3 min` if `--keep-stems`) | same | same |
| **Total · 1 Song Cold (`.pth`-only, `huaguan`)** | **`~13–16 min` (`~0.25–0.35 CU`)** | **`~8–11 min` (`~0.35–0.50 CU`)** | — |
| **Total · 1 Song Cold (`+200MB .index`)** | **`~20–24 min` (`~0.40–0.50 CU`)** | **`~15–19 min` (`~0.55–0.75 CU`)** | — |
| **Total · Song 2..N Warm (`--keep-alive`)** | **`~6.5–8.5 min` (`~0.12–0.16 CU`)** | **`~3.5–5.0 min` (`~0.15–0.20 CU`)** | — |
| **Total · 4-Song Single-VM Batch + AutoPatch** | **`~44 min` (`~1.0–1.5 CU`)** | `~22–28 min` | — |
| **Total · Cloud GPT-SoVITS TTS (`cloud_tts.py`, T4)** | Cold `~4–6 min` (`~0.10 CU`) | Do not use L4 | Warm `~15–30 s` / line |

---

## 6. Post-Run Verification & Billing Safety Checklist

1. **Log Verification (`cover_job.log`)**: Confirm all 5 MSST steps finished (`step1_other.wav` → `step5_dry.wav`), RMS guard logged, `0 ms` patch applied, and 5-point drift reports `0 ms` (±10 ms resolution).
2. **Outputs Present**: `<base>_mix_noclip.mp3` (**primary listening file**), `<base>_mix_raw.mp3`, `<base>_rvc_vocal.mp3`, `<base>_orig_dry_vocal.mp3`.
3. **Audition & Objective RMS Discipline**: Audit BOTH bare vocal and mix at **3 spots**: quiet verse, chorus peak, and late song (`3:45+`). When measuring stereo vs mono RMS in NumPy, NEVER use FFmpeg `-ac 1` (`+3.01 dB` bias) — compute exact `(L + R) / 2`.
4. **Zero-Leak GPU Billing Check (CRITICAL)**: Unless `--keep-alive` is intentionally active for an immediate next song, ALWAYS verify `colab sessions` shows **`No active sessions found`** and `colab usage` shows **`0.00/hr`**. Terminate any `[?]` orphan explicitly via `colab stop -s <endpoint-id>`.

---

## 7. Complete Battle-Tested Pitfall Compendium (29 Verified Guardrails)

### A. Colab Runtime & GPU Billing
1. **NEVER install/run `rclone` inside Colab**: Abuse monitor terminates GPU VMs in `55–75s`.
2. **NEVER use `colab drivemount` for automation**: Interactive browser popups stall unattended jobs.
3. **22-minute idle-kernel reaper**: HTTP `colab download` does not reset idle timer; send lightweight `colab exec` keepalive every `120s`.
4. **Initial `colab exec` WebSocket drops**: Retry detached worker launch (up to 4 attempts) and verify `/content/*.log` exists before polling.
5. **Warm `--keep-alive` stale `.log`/`.done` files**: Delete previous `/content/cover_job.{log,done}` & `/content/cover_manifest.json` (or `tts_job.{log,done}`) before launching the next job on a reused VM.
6. **Transient proxy reset on `session_alive()`**: Treat non-zero `colab sessions` conservatively as alive; only return False when `rc == 0` and session name is omitted.
7. **`colab exec` has NO `-c` flag**: Always execute via `-f <temp.py>`.
8. **Unaliased `[?]` orphan GPUs**: `colab stop --all` ignores `[?]` endpoints left by timed-out `colab new` calls; kill explicitly with `colab stop -s <endpoint-id>`.

### B. Proxy & Transfer
9. **Proxy-aware local `rclone`**: Auto-read Windows system proxy (`HKCU\...\Internet Settings\ProxyServer`) or `HTTP_PROXY`/`HTTPS_PROXY` env vars.
10. **Non-fatal `rclone.conf` writeback notice**: Sandbox `Access is denied` on OAuth token save does not break completed transfers (`rc == 0`).
11. **Slow proxy + uncaught `TimeoutExpired`**: Catch `TimeoutExpired` inside download loops with `300–420s` timeouts & 5 retries; pull MP3s before large FLACs so timeouts never trigger `finally` to kill a finished VM.
12. **Chunked MD5 uploads**: Split >15 MB uploads into chunks, verify remote MD5, and fast-skip matching files on warm VMs.

### C. MSST Separation
13. **Mandatory `--normalization 1.0`**: Default `0.9` silently cuts accompaniment by `-1.12 dB`; `0.0` raises `ValueError`. Install `audio-separator[gpu]` in system Python with `--use_autocast`.
14. **Never skip Step 5 (`denoise_mel_band_roformer_aufr33_sdr_27.9959.ckpt`)**: Leaves subtle noise haze that degrades RVC clarity.
15. **Stem-tag regex & renaming**: Rename outputs `step1_other.wav`..`step5_dry.wav` and parse ONLY regex `_\(([^)]+)\)_` so words like `reverb`/`echo` in model names never invert selection.
16. **Inverted YAML stem tags on `debleed`/dereverb models**: Guard Steps 4–5 with `pick_clean_vocal_stem()` RMS comparison.
17. **Never use `frazer_becruily` (`--preset sota2026`) on J-Rock/anime tracks**: Leaks center-panned choruses into RVC pitch glitches; keep `aufr33_viperx`.

### D. Applio / RVC Math & Inference
18. **1-line `0 ms` zero-drift patch**: `t = t // self.window * self.window` → `t = t // (self.window * 2) * (self.window * 2)` in `Applio/rvc/infer/pipeline.py` L508.
19. **`uv pip install --index-strategy unsafe-best-match`**: Required with `--extra-index-url https://download.pytorch.org/whl/cu126` (cuts Applio install from ~5m to ~1m44s). Set `MPLBACKEND=Agg`.
20. **Always pass `--index-path ""` for `.pth`-only models**: Omitting it crashes Applio CLI; note `protect` is a no-op when `index` is `None`.
21. **`--volume-envelope` physics**: `0.0` crushes vocals `-7.43 dB`; `1.0` causes quiet-verse `-4.6` to `-9.3 dB` dropouts & high-note grit; **`0.25`** is the classic sweet spot.
22. **Applio `hybrid[...]` CLI crash**: `pipeline.py` L307 throws `UnboundLocalError: f0`; use `rmvpe` + `--auto-patch-crepe`.
23. **RVC v2 vs Seed-VC**: Dedicated trained RVC v2 models beat zero-shot Seed-VC on character timbre lock, clean silence floor, and high-energy rock stability.

### E. Mixing & Audition
24. **FFmpeg `amix` mono-collapse trap**: Always upmix 1-ch vocal via `pan=stereo|c0=c0|c1=c0` before `amix`, otherwise the entire stereo backing collapses to mono!
25. **No `aecho` / no multi-stage EQ-reverb-limiter DSP**: Raw 3-track stereo addition + pure linear `-1.0 dBFS` peak scaling preserves natural presence with 0 delay.
26. **FFmpeg `-ac 1` `+3.01 dB` measurement bias**: Always use exact `(L + R) / 2` in NumPy.

### F. Windows Toolchain & GPT-SoVITS
27. **Avoid BlueStacks `ffmpeg.exe`** on Windows (lacks FLAC).
28. **Windows encoding**: `.bat`/`.cmd` must be 100% pure ASCII + CRLF; no UTF-8 BOM on `.py`/`.json`/`.md`.
29. **GPT-SoVITS requirements**: Reference audio + exact transcript are mandatory; `cloud_tts.py` auto-installs `resampy` and locks compatible Gradio.
