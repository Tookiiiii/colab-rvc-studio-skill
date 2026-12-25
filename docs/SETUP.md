# 保姆级配环境与排障手册 (`docs/SETUP.md`)

这份文档补充 `README.md` 里的实操细节，涵盖 **Windows / macOS / Linux** 从零配通 Colab 算力桥、rclone 网盘、代理检测、AI Agent Skill 安装与常见报错排查。

---

## 1. 安装基础依赖

### Windows（推荐）
```powershell
# 1) Python 3.10+ 与完整版 FFmpeg（切勿使用 BlueStacks 自带 ffmpeg）
winget install Python.Python.3.12
winget install Gyan.FFmpeg

# 2) （可选，如需 Google Drive 网盘桥）安装 rclone
winget install Rclone.Rclone
```

### macOS
```bash
brew install python ffmpeg rclone
```

### Linux (Ubuntu / Debian)
```bash
sudo apt update && sudo apt install -y python3 ffmpeg rclone
```

---

## 2. 安装并登录 Google Colab CLI

1. 安装 Google 官方 `google-colab-cli`（推荐使用 `uv` 秒装，安装后确认能运行 `colab -h`；Linux/macOS/Windows 默认安装在 `~/.local/bin/colab`；**加 `--with keyrings.alt` 可避免无头 Linux / 云端 VM / WSL2 缺少桌面钥匙串导致登录态无法保存**）：
   ```bash
   uv tool install --with keyrings.alt google-colab-cli
   colab -h
   ```
2. 首次触发 OAuth2 登录（官方 `google-colab-cli` **没有** `colab login` 子命令，直接运行 `colab usage` 即可自动触发授权流程）：
   - **Linux / macOS（尤其无头服务器 / 云端非交互终端）**：
     ```bash
     PYTHONUNBUFFERED=1 colab usage
     ```
   - **Windows（PowerShell / CMD）**：直接运行（PowerShell 不支持 `VAR=1 cmd` 前缀语法）：
     ```powershell
     colab usage
     ```
   按终端输出的授权链接在浏览器登录你的 Google 账号（免费 T4 账号或 Colab Pro 账号均可），把页面显示的授权码（Authorization Code）粘回终端即可完成持久化登录。
3. 验证授权是否生效：
   ```bash
   colab usage
   colab sessions
   ```
   - 能看到 `Current balance` / `Active assignments: 0` 即表示打通。

> 💡 **云端 Antigravity (Ubuntu Linux VM) 特别提示**：如果机器已登录 Antigravity 官方 `gdrive` 插件（`gdrive auth status` 显示 `Logged in`），**完全不需要配 `rclone`**！只需装好 `ffmpeg`（`sudo apt-get update && sudo apt-get install -y ffmpeg`）和 `google-colab-cli`（`uv tool install --with keyrings.alt google-colab-cli`，再用 `PYTHONUNBUFFERED=1 colab usage` 完成一次授权），用 `gdrive readonly download` 拉取模型与原曲后加 `--no-drive-sync` 跑 `cloud_cover.py`，跑完再用 `gdrive mutate upload` 回传即可——海外骨干网直连速度极快！

---

## 3. （可选）配置本机 `rclone` 连 Google Drive

如果你只打算放几个本地 `.pth` 模型在 `./models/` 里、并用 `--no-drive-sync` 跑翻唱，可以**直接跳过本节**。

如果你想把几十 GB 的模型和原曲长期放进 Google Drive、跑完自动备份成品：

1. 在终端执行：
   ```bash
   rclone config
   ```
2. 按交互提示依次选择：
   - `n`（New remote）
   - `name>` 输入 `gdrive`
   - `Storage>` 输入 `drive`（Google Drive）
   - `client_id>`、`client_secret>` 直接回车留空
   - `scope>` 选 `1`（Full access）
   - `service_account_file>` 回车留空
   - `Edit advanced config?` 选 `n`
   - `Use web browser to automatically authenticate?` 选 `y`，在弹出的浏览器里登录你的 Google 账号并允许权限
   - `Configure as Shared Drive?` 选 `n` → `y` 确认保存 → `q` 退出
3. 验证网盘连通（国内网络如果挂了代理，先开启系统代理或设置 `HTTPS_PROXY`）：
   ```bash
   # Windows PowerShell 示例（本脚本会自动读 Windows 系统代理，手动测时可临时设）
   $env:HTTPS_PROXY="http://127.0.0.1:7890"
   rclone lsd gdrive:AI_Voice_Studio
   ```
   - 如果还没建文件夹，运行 `rclone mkdir gdrive:AI_Voice_Studio/RVC/models` 即可自动创建。

---

## 4. `studio_config.json` 配置说明

脚本会自动探测 `colab`、`rclone`、`ffmpeg`、`ffprobe` 以及 Windows 系统代理，**大多数情况下甚至不需要创建配置文件**。

如果你把模型库放在了别的盘（例如 `E:\VoiceModels`），或者 `rclone` / `ffmpeg` 不在 `PATH` 里，复制一份模板按需填写即可：

```bash
cp studio_config.example.json studio_config.json
```

字段说明：
| 字段 | 含义 | 默认值 |
| :--- | :--- | :--- |
| `colab_exe` | `colab` 可执行文件路径 | 自动在 `PATH` 与 `~/.local/bin/` 查找 |
| `rclone_exe` | `rclone` 可执行文件路径 | 自动在 `PATH` 与 `./bin/` 查找 |
| `rclone_conf` | `rclone.conf` 路径 | `~/.config/rclone/rclone.conf` |
| `rclone_remote` | `rclone` 远端名称 | `"gdrive"` |
| `drive_root` | Google Drive 根文件夹名 | `"AI_Voice_Studio"` |
| `ffmpeg_exe` / `ffprobe_exe` | 完整版 FFmpeg / FFprobe 路径 | 自动从 `PATH` 查找并跳过 BlueStacks |
| `models_dir` | 本地 RVC 模型缓存目录 | `"./models"` |
| `gsv_models_dir` | 本地 GPT-SoVITS 权重缓存目录 | `"./gsv_models"` |
| `gsv_refs_dir` | 本地 GPT-SoVITS 参考音频目录 | `"./refs"` |
| `output_dir` | 成品输出目录 | `"./output"` |
| `default_gpu` | 默认 GPU（`T4` 或 `L4`） | `"T4"` |
| `proxy` | 手动指定代理（留空则自动读系统代理/环境变量） | `""` |

---

## 5. 配置 GPT-SoVITS 角色配音 (`characters.json`)

如需使用 `scripts/cloud_tts.py --char <角色名>`：

1. 复制模板：`cp characters.example.json characters.json`
2. 填入你的角色 GPT `.ckpt`、SoVITS `.pth`（可以是本地绝对路径，也可以是 `GPT-SoVITS/` 下的相对路径）以及中/日文参考音频路径与**准确参考台词文本**（GPT-SoVITS 推理强依赖参考音频与准确台词）。
3. 也可以不写 JSON，直接通过命令行传参：
   ```bash
   python -u scripts/cloud_tts.py \
     --gpt "./gsv_models/char.ckpt" \
     --sovits "./gsv_models/char.pth" \
     --ref-audio "./refs/char_ref.wav" \
     --ref-text "这是参考音频里实际说出的台词" \
     --ref-lang 中文 \
     --text "要新合成的目标台词" \
     --lang 中文 --out line_01.wav --no-drive-sync --gpu T4
   ```

---

## 6. 把 Skill 安装到各大 AI Agent

把本仓库中的 `skills/msst-rvc-cover/` 目录放入对应 Agent 的技能目录，重开会话即可自动生效：

| AI Agent | 目标技能目录 |
| :--- | :--- |
| **Antigravity** | `~/.gemini/config/skills/msst-rvc-cover/` |
| **Codex** | `~/.codex/skills/msst-rvc-cover/` |
| **Claude Code** | `~/.claude/skills/msst-rvc-cover/` |
| **Agent Skills CLI** | `npx skills add Tookiiiii/colab-rvc-studio-skill` |

> 提示：安装完 Skill 后，记得把本仓库放在一个固定位置（例如 `~/colab-rvc-studio-skill`），第一次使用时告诉 Agent 仓库路径，或者直接在仓库根目录打开会话，它就会先跑 `python scripts/check_env.py` 确认环境无误再开始干活。

---

## 7. 常见报错快速排障

### Q1：`rclone` 报 `Access is denied` 写入 `rclone.conf`，任务失败了吗？
没有！某些终端沙箱禁止 `rclone` 在刷新 OAuth Token 后回写配置文件，但传输本身已成功完成（看最后的 `Drive sync rc=0` 即可）。

### Q2：上传 `.index` 特别慢怎么办？
40kHz 模型的 `.index` 通常有 `150–210 MB`。如果代理节点限速在 `150–350 KB/s`，单次上传需要 7～10 分钟。建议：
- 优先使用 48kHz 纯 `.pth` 模型（仅 ~55MB，1.5～2.5 分钟传完）；
- 或切一条高速代理节点；
- 连续翻唱多首歌时加上 `--keep-alive`，温热容器会校验远端 MD5，第 2 首歌起 **0 秒跳过上传**！

### Q3：中途断网或手动 Ctrl+C 终止后，怎么确认没漏关 Colab 机器？
务必马上执行：
```bash
colab sessions
colab usage
```
如果看到类似 `[?] gpu-l4-xxxx` 的无名孤儿实例（`colab stop --all` 关不掉它！），必须直接按端点 ID 关停：
```bash
colab stop -s gpu-l4-xxxx
```
确认 `Active assignments: 0` 且 `Usage rate: 0.00/hr` 即可放心。

### Q4：为什么 `ffmpeg` 解码 `.flac` 报错？
大概率撞上了 Windows 上 BlueStacks 模拟器自带的阉割版 `ffmpeg.exe`。请安装完整版 FFmpeg（`winget install Gyan.FFmpeg`），或在 `studio_config.json` 中显式填写完整版 `ffmpeg_exe` 和 `ffprobe_exe` 路径。
