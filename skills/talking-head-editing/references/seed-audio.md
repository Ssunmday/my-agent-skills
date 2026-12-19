# SeedAudio 配音规范

本参考用于任务明确要求生成新口播或局部补录语音的场景。调用前以当前环境实际暴露的工具入参为准，以返回的音频文件与工具回执为准。

## 1. 工具与入参路由

| 场景 | 工具与核心输入 |
| :--- | :--- |
| 无指定参考音频（常规新配音 / 旁白） | `text_to_audio_plus`，传入 `prompt` |
| 有指定参考音频（沿用原主讲人音色 / 局部补词改词） | `audio_to_audio_plus`，传入 `prompt` 与 1–3 条 `audio_reference_url_list` |
| 整篇固定个人音色（长期/多段强一致） | 先调用 `voice_clone` 克隆音色，再生成人声 |

## 2. 提示词与参考音频约定

- 将已确认的完整目标台词、说话人及确定好的语气写入请求；口播精剪保留原给定台词。需要干声时在提示词中明确“仅输出纯人声干声，不含背景音乐与环境音”。
- 使用 `audio_to_audio_plus` 时，按参考音频在提示词中首次出现的顺序编号为 `@音频1`、`@音频2`、`@音频3`，同一参考复用同一编号；实际链接仅放入 `audio_reference_url_list` 数组，顺序与编号一一对应。
- 参考音频为本地截取片段且工具要求 HTTPS URL 时，使用工作台内置上传能力换取可访问链接填入 `audio_reference_url_list`。参考音频超过 3 条时先筛选最干净的 1–3 条。
- 仅在明确指定生成时长且位于 1–120 秒范围内时，传入整数 `duration`。

## 3. 与 `narration.py` 和时间轴衔接

- **单条整轨配音（推荐）**：一次生成完整音轨 `seed-result.wav` 时，写入单条 `master` 绑定接入 `narration.py`，整轨替换原声时在成片校验传入 `talking_head.py verify --skip-audio --narration narration.json`：
  - `script.json`：`{"text":"完整台词。","sentences":[{"id":"master","text":"完整台词。"}]}`
  - `audio-bindings.json`：`{"sentences":[{"id":"master","text":"完整台词。","audio_path":"seed-result.wav"}]}`
- **分句配音**：按句生成多条 WAV 时，按句 ID 顺序逐条绑定至 `script.json` 与 `audio-bindings.json`。
- 产出音频后先用 `ffprobe` 核对时长与声道，核查说话人、停顿、台词完整度与尾音。句级字幕直接传 `talking_head.py captions MAP narration.json --output-clock` 生成；若需精细词级/短语级字幕，对 `narration.wav` 经 `run_mediakit.py` 运行一次 `video asr-subtitles` 补齐词级计时，以原剧本文案校正专有名词、数字与错别字后传 `--output-clock --group-words` 生成。
