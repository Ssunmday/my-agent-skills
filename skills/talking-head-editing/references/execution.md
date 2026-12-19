# 执行与脚本契约

本参考定义 `talking-head-editing` 的命令行工具调用规范、审图回执契约、豆包侧 TTS 衔接方式以及 `talking_head.py` 全步骤用法。

## 1. MediaKit CLI 封装调用

所有 `mediakit-cli` 业务调用与任务轮询统一经由 `scripts/run_mediakit.py` 执行，沿用豆包工作台默认注入的运行环境与鉴权配置：

```bash
# 元数据探测（本地文件可直接用 ffprobe；URL 或需统一元数据字段时调用）
python3 scripts/run_mediakit.py "$WORK/probe.json" video probe-video-metadata --video-url "$VIDEO_INPUT"
python3 scripts/run_mediakit.py "$WORK/probe-audio.json" audio probe-audio-metadata --audio-url "$AUDIO_INPUT"

# 语音转写（视频或音频二选一）
python3 scripts/run_mediakit.py "$WORK/asr-submit.json" video asr-subtitles --video-url "$VIDEO_INPUT"
python3 scripts/run_mediakit.py "$WORK/asr-submit.json" video asr-subtitles --audio-url "$AUDIO_INPUT"

# 轮询异步任务（复用真实 task_id，不重复提交）
python3 scripts/run_mediakit.py "$WORK/asr-result.json" shared query-task \
  --task-id "$TASK_ID" --poll-complete --max-poll-timeout-seconds 60
```

- `run_mediakit.py` 会将完整响应落盘至 `<result_file>`，stdout 仅返回精简回执（`status`、`task_id`、`request_id`、`result_file`、`next_action`）。
- 需要非语音音频理解时，检查当前 `video video-understand-router --schema` 契约并仅请求音频分析；需要抽帧时可使用本地 `ffmpeg` 或 `video extract-frames`。

## 2. 本地审图拼图与审查说明

`talking_head.py inspect`、`talking_head.py verify` 与 `hyperframe_helper.py render` 在本地生成拼图后，会在返回 JSON 中直接附带：

- `review_images`：每张拼图的 `id`、本地绝对路径 `file`、`batch` 批次号及每个格子的 `tiles` 时间/角色索引；
- `review_instructions`：当前 `stage`、分批策略 `batch_policy`、`batches` 分批清单及 `checklist` 重点检查项。

审图规则：
1. 每批最多查看 **4 张拼图**（或 **2 张细节图**），按 `batches` 顺序全部审完后再汇总结论；
2. 审图结果立即以文字形式记录到任务本地审查记录（含图片 ID、观察事实、缺陷与修改项），未变更的图片直接复用结论；
3. 所有源片、预览、动效与成片复核共享每个输出最多 **2 轮** 质检修订预算。

## 3. 可选新配音（对接豆包 SeedAudio）

仅当明确要求重新配音或局部补录时启用配音分支，配音工具路由、参考音频编号与精细词级转写校正规约见 [SeedAudio 配音规范](seed-audio.md)。产出 WAV 后通过 `narration.py` 绑定并校验时间回执：

```bash
python3 scripts/narration.py build "$WORK/script.json" "$WORK/audio-bindings.json" \
  --output "$WORK/narration.wav" --receipt "$WORK/narration.json"
python3 scripts/narration.py verify "$WORK/narration.json"
```

生成的 `narration.json`（或配音转写校正后的输出时钟词级 JSON）通过 `talking_head.py captions --output-clock` 直接生成输出时钟字幕。

## 4. 使用 `talking_head.py` 执行剪辑

`scripts/talking_head.py` 仅依赖 Python 3.9+ 标准库与 `ffmpeg`/`ffprobe`，所有步骤共享同一个 `--work` 目录并输出 JSON：

| 步骤 | 命令 | 输入 | 输出 |
| :--- | :--- | :--- | :--- |
| 1 | `map PLAN --input-manifest INPUTS` | 完整输入视频清单 `input-manifest.json` + 切点计划 `plan.json` | `source-output-map.json` |
| 2 | `captions MAP CUES [--asr ASR] [--output-clock] [--font-file F]` | 源时钟字幕数组或 `asr-result.json`（纠错时基于原生 ASR 时码修改文本，切勿照抄切点伪造时码；新配音输出时钟字幕加 `--output-clock`） | `captions.srt`、`captions.ass`、`captions.json`、`fonts/`、可选跨句串行 `warnings` |
| 3 | `inspect MAP [--at N:T]` | `source-output-map.json` | `inspect/sheet.jpg`、`manifest.json`、`review_images`、`review_instructions`、可选连续发声切口 `warnings` |
| 4 | `filtergraph MAP [--captions ASS] [--extra-graph F] [--extra-input ARGS]` | `source-output-map.json` | `render-filtergraph.txt`、`render-command.json`、`render-command.sh` |
| 5 | `encode COMMAND [--preview S] [--lock F] [--deadline ISO]` | `render-command.json` | 目标视频文件与 `encode-metrics.json` |
| 6 | `verify MAP OUTPUT [--captions captions.json] [--asr ASR] [--skip-asr-check] [--narration narration.json] [--skip-audio]` | `source-output-map.json` + 成品视频 | `verification.json`、`verify-frames/`、`verify-sheets/`、`review_images`、`review_instructions` |

- 核心文件最小 JSON 结构：`input-manifest.json` 为 `{"sources":[{"id":"source-01","path":"inputs/first.mp4","required":true}]}`（必用源片未覆盖会报错阻断）；`plan.json` 为 `{"cuts":[{"source":"inputs/first.mp4","source_in":0.20,"source_out":33.32}]}`；源时钟 `cues.json` 为 `[{"source":"inputs/first.mp4","start":0.32,"end":2.18,"text":"大家好，我是李明。"}]`（单源片也可直接传或改写 `asr-result.json`，句尾轻度静音余量自动贴合切点；脚本自动对照 `$WORK/asr-result.json` 回显跨句串行 `warnings`）。
- 画中画、透明动效叠加、BGM 混音与转场通过 `--extra-input` 与 `--extra-graph` 接入（消费 `[basev]`/`[capv]` 与 `[basea]`，输出 `[vout]` 与 `[aout]`）。默认 `--captions` 先将字幕烧录到 `[capv]`；当动态前景遮罩或覆盖层经过底部字幕安全区时，省略 `--captions` 并在 `--extra-graph` 末尾挂载 `ass` 滤镜输出 `[vout]`，确保口播字幕始终处于最顶层。新配音整轨替换原声时，`verify` 同时传 `--skip-audio --narration narration.json` 校验配音落点。
- 全屏片头/章节卡/片尾直接作为独立 `source` cut 写入 `plan.json`，由 `map` 统一计算输出时钟并映射口播字幕。仅当检测到运行环境未安装本地 `ffmpeg`/`ffprobe` 可执行文件时，才回退调用宿主提供的云端视频裁剪拼接、音画合流与字幕压制工具交付成片。
