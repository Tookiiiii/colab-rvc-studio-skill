# 🎸 Colab RVC Studio Skill — 把 56GB 邦多利二创翻唱/配音工作室搬上 Google Colab

> **一份专为 BanG Dream!（邦多利）及日摇/二次元二创玩家打造的开源自动化工作流 & AI Agent Skill。**
> 告别动辄 50GB+ 的本地整合包与笔记本风扇起飞——本机只需留几个轻量脚本和 50MB 的角色权重，把最吃算力的 **5 步 MSST 音源分离 + Applio RVC 翻唱 + GPT-SoVITS 角色配音** 统统交给 Google Colab 云端 GPU（免费 T4 / Pro 赠 L4），装进你的 AI Agent 后，**一句话就能让角色帮你唱完整首歌、自动关机护算力点、顺手同步回 Google Drive。**

---

## 为什么折腾这套方案？

做过邦多利翻唱、二创配音视频的邦 u，大概都经历过同一种崩溃：

- 本地攒齐一套 **MSST 分离整合包 + Applio / RVC + GPT-SoVITS + 各种预训练底模**，轻轻松松吃掉 **50GB～60GB 硬盘空间**；
- 每次想让喜多或友希那唱首新歌，得手动按顺序切 5 个 MSST 模型、再打开 RVC 调参、最后拿剪辑软件对轨混音，笔记本风扇转得像要原地起飞；
- 明明手头有 Google Colab（哪怕免费版也送 **16GB 显存 T4**，开了 Colab Pro 更有 **100+ 算力点** 跑 L4），可真想把整套音频流水线搬上去，却发现“**连云端**”这件事本身处处是暗雷。

所以我干脆把这套踩完所有坑的云端工作室打包开源，做成了**既能命令行一行直接跑、也能直接装进 AI Agent（Antigravity / Codex / Claude Code / Cursor）的标准化 Skill**。这篇 README 就像一篇实战介绍博客，重点把**前置准备工作**和**稳定连云端的全流程**讲透，帮所有邦 u 少走弯路、直接开唱！

---

## 一、最核心的难点：为什么普通人连 Colab 总翻车？

很多人尝试在 Colab 里自动化跑音频工具，最后十有八九死在下面四颗隐形地雷上：

1. **在 Colab 里装 `rclone` 同步网盘 → 1 分钟被强杀**：Google Colab 的防滥用监控对容器内跑 `rclone` 极其敏感，实测 **55～75 秒内直接掐掉整台 GPU 实例**。
2. **用 `colab drivemount` 挂云盘 → 弹窗卡死自动化**：每次开临时机都要在浏览器里手工点一轮 OAuth 授权，不仅烦人，还经常卡在“Please close this tab”不回执。
3. **后台 `nohup` 跑长任务 → 22 分钟闲置强杀**：只靠 HTTP 下载轮询日志**不算** Jupyter 内核活跃！一首歌刚跑完分离正准备推理，容器突然原地蒸发。
4. **申请 L4 超时留下 `[?]` 无名孤儿机 → 偷偷扣算力点**：普通 `colab stop --all` 根本关不掉没有别名的 `[?]` 实例，一晚上能白白烧光几十点算力。

### 我们的解法：零弹窗本机代理桥（Zero-Click Local Bridge）

为了把上面四颗雷一次清零，整个云端链路长这样：

```text
[你的本地电脑 (Windows / macOS / Linux)]                     [Google Colab 临时 GPU 实例]
  1. 本地模型缓存 ./models/<角色名>/                            (容器内绝不装 rclone、绝不碰网盘凭证!)
     (缺失时由本机 rclone 自动走系统代理从 Drive 拉一次)
  2. 准备原曲 (本地音频路径，或直接 drive:<文件名>)
  3. 申请 GPU (默认 T4 秒开；若指定 L4 拥堵则清孤儿并回退 T4)
  4. 15MB 分片 + 远端 MD5 校验 `colab upload`  ──────────────►  /content/in_song.* 与 /content/models/
     (温热容器复用时 MD5 一致直接秒跳过!)
  5. 清理旧状态 + 后台 nohup 启动工作脚本  ──────────────────►  /content/cover_worker.py:
                                                                 ① 系统 Python 装 audio-separator[gpu]
                                                                 ② 跑完整 5 步 MSST (互补链 + 满血 norm=1.0)
                                                                 ③ uv 极速装 Applio + 自动打 0ms 零漂移补丁
                                                                 ④ RVC 推理 (+ 可选极限高音外科补丁)
                                                                 ⑤ 32-bit 浮点直加 + 线性 -1.0 dBFS 防爆音
  6. 每 20 秒拉取远端进度日志
     + 每 120 秒发一次极轻 `colab exec` 心跳续命 (彻底免疫 22 分钟闲置强杀!)
  7. 优先拉回轻量 320k MP3 (420s 超时 + 5 次重试)  ◄──────────  /content/cover_out/*
  8. finally 块强制 `colab stop` + 核验 0 活跃计费机
  9. (可选) 本机 rclone 静默把成品同步回 Google Drive
```

一句话总结：**云端只干纯 GPU 计算，凭证和网盘同步全留在你自己的本机，全程零浏览器弹窗、不断连、不丢机、不偷跑算力。**

---

## 二、准备工作：保姆级四步配通（约 10 分钟）

> 💡 **贴心提示**：如果你想先零门槛尝鲜，**Google Drive 和 `rclone` 甚至不是必需的**！只要本机装好 Python + `colab` CLI，把你自己的 `.pth` 放到 `./models/<角色名>/` 里，加一个 `--no-drive-sync` 参数就能立刻跑起来；需要云盘存档与跨设备同步时再配 `rclone` 即可。

### 第 1 步：装好基础工具 & 授权 Colab CLI

1. **Python 3.10+** 与 **完整版 FFmpeg**（推荐 `winget install Gyan.FFmpeg` / `scoop install ffmpeg` / `brew install ffmpeg`；Windows 用户注意避开 BlueStacks 自带的不支持 FLAC 的阉割版 `ffmpeg.exe`）。
2. **安装官方 `google-colab-cli` 并完成一次登录授权**：
   ```bash
   # 推荐用 uv 一键安装（会装进 ~/.local/bin/colab；加 --with keyrings.alt 确保无头 Linux / 云端 VM / WSL2 也能持久保存登录态）：
   uv tool install --with keyrings.alt google-colab-cli

   # 官方 google-colab-cli 没有 `colab login` 子命令，首次运行 `colab usage` 会自动触发 Google OAuth2 授权：
   # - Linux / macOS（尤其云端无头/非交互终端，加 PYTHONUNBUFFERED=1 防止提示缓冲）：
   PYTHONUNBUFFERED=1 colab usage
   # - Windows (PowerShell / CMD，注意 PowerShell 不支持 VAR=1 前缀，直接运行即可)：
   colab usage

   # 按终端提示在浏览器完成授权并粘贴回调码；再次看到余额/配额即代表云端算力钥匙已配好：
   colab usage
   ```
   - 免费 Google 账号即可使用 **T4 GPU**；Colab Pro 账号可额外使用更快的 **L4**（并查看算力点余额）。

### 第 2 步：准备你的模型目录（本地直用 or Google Drive 网盘桥）

本仓库**不包含任何角色权重或原曲音频**，请准备好你自己训练或合法获取的 RVC `.pth`（可选 `.index`）及 GPT-SoVITS 模型。

- **方案 A · 纯本地极简模式（最快上手）**：
  直接在本仓库根目录建一个 `models/` 文件夹，按角色名分目录放进去即可：
  ```text
  colab-rvc-studio-skill/
  └── models/
      └── MyCharacter/
          ├── MyCharacter.pth
          └── added_IVF...index   # 可选，48kHz 纯 .pth 模型无需 index
  ```
- **方案 B · 本地 + Google Drive 云盘桥（推荐，彻底解放本地硬盘）**：
  1. 在你的 Google Drive 根目录新建 `AI_Voice_Studio/`，按下面结构整理：
     ```text
     Google Drive / AI_Voice_Studio/
     ├── MSST/input/               # （可选）存原曲，命令行可用 drive:xxx.mp3 直接调
     ├── RVC/
     │   ├── models/<角色名>/      # 放每个角色的 .pth 和可选 .index
     │   └── output/               # 脚本跑完后会自动把成品同步到这里！
     └── GPT-SoVITS/               # （可选，做云端角色配音时使用）
         ├── GPT_weights_v2ProPlus/
         ├── SoVITS_weights_v2ProPlus/
         ├── 参考/                 # 角色参考音频
         └── output/               # 云端配音成品自动回传目录
     ```
  2. 本机安装 [rclone](https://rclone.org/)，执行一次 `rclone config` 新建名为 `gdrive` 的 Google Drive 远端即可（Windows 下如果挂了系统代理，本脚本会自动读取系统代理，无需手动折腾环境变量；详细步骤见 [docs/SETUP.md](./docs/SETUP.md)）。

### 第 3 步：克隆仓库 & 跑一遍“环境体检医生”

```bash
git clone https://github.com/Tookiiiii/colab-rvc-studio-skill.git
cd colab-rvc-studio-skill

# （可选）如需自定义路径/代理/云盘名，复制示例配置按需修改：
cp studio_config.example.json studio_config.json

# 一键体检本地工具、代理、Colab 授权、rclone 与模型目录：
python scripts/check_env.py
```

只要最后打印出 **`Result: READY TO ROCK!`**，你的云端二创工作室就彻底打通啦！

### 第 4 步：把 Skill 装进你的 AI Agent（真正实现一句话炼歌）

这个仓库自带符合主流 Agent 规范的 `skills/msst-rvc-cover/` 技能包，把所有云端参数、避坑规则、特化决策表和计时估算都写进了 `SKILL.md`：

- **Antigravity**：把 `skills/msst-rvc-cover` 复制到 `~/.gemini/config/skills/msst-rvc-cover`
- **Codex**：把 `skills/msst-rvc-cover` 复制到 `~/.codex/skills/msst-rvc-cover`
- **Claude Code**：把 `skills/msst-rvc-cover` 复制到 `~/.claude/skills/msst-rvc-cover`
- 或在任意支持的 Agent Skills CLI 中直接安装本仓库：`npx skills add Tookiiiii/colab-rvc-studio-skill`

---

## 三、全流程实战：两种打开方式

### 方式 A · 装好 Skill 后，直接给 AI Agent 发一句话

只要你把技能装进 Agent，以后连参数都不用记，直接像和搭档聊天一样丢需求：

- **日常单曲翻唱**：
  > “帮我用 `MyCharacter` 模型把桌面上的 `Song.mp3` 翻唱一下，跑完记得关 Colab 卡。”
- **遇到高音极难的硬核摇滚（如 Roselia 700Hz+ 曲目）**：
  > “这首副歌高音特别难唱，帮我加上外科高音补丁（`--auto-patch-crepe`）跑一版。”
- **一口气连翻三首歌省时间**：
  > “把桌面这三首歌用同一台温热 Colab 机器连着翻完，最后一首跑完再关机。”
- **顺手配几句角色旁白**：
  > “用云端 GPT-SoVITS 给角色配一句中文台词：‘今天也一起加油吧！’”

### 方式 B · 命令行一行直接开跑

```bash
# 1) 标准单曲翻唱（默认 T4 秒开 + 5步互补MSST + 0ms零漂移补丁 + 自动关机护算力点）
python -u scripts/cloud_cover.py \
  --song "path/to/song.mp3" \
  --model MyCharacter --gpu T4

#    纯本地不连 Google Drive 版本：
python -u scripts/cloud_cover.py \
  --song "path/to/song.mp3" \
  --model-dir "./models/MyCharacter" --no-drive-sync --gpu T4

# 2) 极端高音/怒音摇滚曲目（开启 --auto-patch-crepe 外科补丁，只在半八度/断帧静音谷局部修补）
python -u scripts/cloud_cover.py \
  --song "path/to/hard_rock.flac" \
  --model MyCharacter --auto-patch-crepe --gpu T4

# 3) 同一台温热机器批量连翻多首歌（前 N-1 首加 --keep-alive 复用环境提速 2 倍，最后一首不加即自动关机！）
python -u scripts/cloud_cover.py --song "song1.mp3" --model MyCharacter --gpu T4 --session batch1 --keep-alive
python -u scripts/cloud_cover.py --song "song2.mp3" --model MyCharacter --gpu T4 --session batch1

# 4) 云端 GPT-SoVITS v2ProPlus 角色配音（先复制 characters.example.json -> characters.json 配置角色）
python -u scripts/cloud_tts.py \
  --char example_char --text "你好呀，今天也一起加油吧！" --lang 中文 --out demo.wav --gpu T4
```

### 跑完后你会拿到什么？

输出默认落在 `./output/<歌名>_<角色名>_.../`（配置了 `rclone` 时同步备份一份到 Drive `RVC/output/`）：

| 文件名 | 用途说明 |
| :--- | :--- |
| **`*_mix_noclip.mp3`** | **直接试听 / 发视频的首选成品**（纯线性 `-1.0 dBFS` 缩放，0 削波、0 限幅染色） |
| `*_mix_raw.mp3` | 1:1:1 原始直加混音参考 |
| `*_rvc_vocal.mp3` | 翻唱后的纯净干声（方便自行拖进 AU/DAW 二次混音） |
| `*_orig_dry_vocal.mp3` | MSST 5 步抽出的原唱干声（方便排查问题是出在分离还是模型） |

*(加 `--keep-stems` 可顺带拉回无损 FLAC 分轨并在本机 2 秒合成 32-bit 浮点 `*_mix_raw.wav`。)*

---

## 四、每轮实测耗时与算力点（CU）参考

以下数据均基于真实 4:00～5:35 日摇曲目实测（含约 350～500 KB/s 代理上传时间）：

| 场景 | Colab **T4** (~1.17 CU/hr，秒开稳跑) | Colab **L4** (~1.9–2.7 CU/hr，更快但偶发排队) |
| :--- | :--- | :--- |
| **冷启动单曲**（~55MB `.pth` 模型） | **`~13–16 分钟`**（`~0.25–0.35 CU`） | **`~8–11 分钟`**（`~0.35–0.50 CU`） |
| **冷启动单曲**（带 ~200MB `.index`） | **`~20–24 分钟`**（主要是上传 `.index`） | **`~15–19 分钟`** |
| **温热容器连跑第 2..N 首**（`--keep-alive`） | **`~6.5–8.5 分钟`**（`~0.12–0.16 CU`） | **`~3.5–5.0 分钟`**（`~0.15–0.20 CU`） |
| **4 首连跑 + 外科高音补丁（实测）** | **`~44 分钟`**（总计 `~1.0–1.5 CU`） | `~22–28 分钟` |
| **云端 GPT-SoVITS 配音**（建议固定 T4） | 冷启 **`~4–6 分钟`** / 热机 **`15–30 秒/句`** | 无需开 L4 |

---

## 五、关于音质与内置调优（简要说明）

这篇介绍把重心放在“把工作室稳稳搬上云端”，漫长的调音对比和排障实验就不在这里赘述了；你只需要知道，脚本默认已经替你焊死了几条经过多轮实测验证的最佳底线：

- **默认 `--preset huaguan` 完整 5 步 MSST**：同源互补伴奏/人声提取（零频段空洞且提速 2 倍）→ 专为日摇居中副歌保留的 `aufr33_viperx` 分离和声 → 去混响 → **绝不跳过第 5 步降噪**，并强制 `--normalization 1.0` 与 RMS 标签防倒挂守卫。
- **内置 1 行源码补丁根治 RVC 祖传 `10ms/块` 时序漂移**：自动修补 `Applio/rvc/infer/pipeline.py` 分块对齐 Bug，把 4～5 分钟长歌尾段常见的 `20–50ms` 提前抢拍彻底归零（每轮自动 5 点核验 `0 ms`），彻底告别“人声像被 P 进去”的割裂感。
- **可选 `--auto-patch-crepe` 外科高音补丁**：正常段 95%+ 保留 `rmvpe` 的自然灵动音色，仅在极端高音半八度误判或断帧处，于前后静音谷用 100ms 余弦淡化精准修补。
- **严禁乱叠多级 EQ / 混响 / 压限**：默认采用严格 32-bit 浮点三轨立体声直加 + 整曲统一纯线性缩放到 `-1.0 dBFS`，保住原曲气势又绝不平缓段发虚。

> 📖 **延伸阅读（技术深挖 & 试听成品）**：
> 如果你好奇我们是怎么从零复现本地效果、如何对比新一代扩散模型 Seed-VC、又如何从远古日志里顺藤摸瓜挖出 RVC 祖传 `10ms/块` 时序漂移 Bug 并用 1 行代码封神的，欢迎移步我的博客全文（内含 4 首 Roselia 喜多实测成品在线试听）：
> 👉 **[从本地 56GB 到 Colab 云端：一次 MSST + RVC + Seed-VC 的极限排障与翻唱复现](https://tookiii.me/posts/colab-cloud-rvc-msst-seedvc-debugging/)**

---

## 六、仓库结构与更多文档

```text
colab-rvc-studio-skill/
├── README.md                          # 你正在看的介绍向指南
├── docs/SETUP.md                      # Windows / macOS / Linux 保姆级配环境与排障手册
├── studio_config.example.json         # 本地路径、代理与云盘配置模板
├── characters.example.json            # GPT-SoVITS 角色配音配置模板
├── scripts/
│   ├── check_env.py                   # 一键环境与云端桥体检脚本
│   ├── cloud_cover.py                 # 云端 5 步 MSST + 0ms 零漂移 RVC 翻唱主程序
│   ├── cloud_tts.py                   # 云端 GPT-SoVITS v2ProPlus 角色配音主程序
│   ├── _colab_async.py                # 抗代理抖动 Colab CLI 异步调度器
│   └── _studio_config.py              # 跨平台配置与代理自动探路模块
└── skills/
    └── msst-rvc-cover/                # 可直接装进 Antigravity / Codex / Claude Code 的标准 Skill
        ├── SKILL.md
        ├── agents/openai.yaml
        └── scripts/
            ├── mix_cover_raw.ps1
            └── mix_cover_raw.sh
```

---

## 合规说明 & 致谢

- 本项目以 **MIT License** 开源，**不包含任何受版权保护的歌曲、伴奏、角色声学模型权重或个人凭证**；所有音频与模型需由用户自行合法准备，请勿将合成内容用于商业侵权或冒充他人身份，尊重原作与声优权益。
- 致谢上游优秀开源项目：[python-audio-separator](https://github.com/nomadkaraoke/python-audio-separator) / MSST-WebUI 社区模型作者、[Applio](https://github.com/IAHispano/Applio) / RVC、[GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS)、[rclone](https://rclone.org/) 与 Google Colab CLI。

愿每一个硬盘告急却心里燃着乐队魂的邦 u，都能轻装上阵，把脑海里那首跨团联动痛快唱出来 🎸✨
