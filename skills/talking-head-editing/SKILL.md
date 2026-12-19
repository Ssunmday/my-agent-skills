---
name: talking-head-editing
description: >-
  面向口播、访谈、视频播客与知识讲解视频，去除口误、重说和无意义停顿，
  优化讲述结构与节奏，并完成字幕对齐、画中画证据展示和动效包装。
  支持输出剪辑方案、局部修订或交付 MP4 成片，保留原话含义与音画同步。
  不用于长视频高光切片或跨语种译制
metadata:
  display_name: 口播视频精剪
  privacyPolicyUrl: https://docs.volcengine.com/docs/legal-agreements/volcano-engines-privacy-policy?lang=zh
---

# 口播视频剪辑

## 概述

基于原始素材与需求文档完成口播视频精剪、字幕对齐、证据画中画与动效包装。以主讲人表达、逻辑归属与节奏表现为主轴，辅助画面与动效须承担明确信息职责并留足阅读时间。

## 使用场景

对已有口播、访谈、视频播客、知识讲解与解说视频执行单条成片精剪（去口误、重说与无意义停顿）、时间轴对齐字幕、画中画证据展示以及片头/人名条/章节卡/重点花字动效包装；支持仅输出剪辑方案、局部修订或交付完整 MP4 成片。

## 工具与能力分工

运行本地脚本前确认 Node.js ≥20 可用。

| 环节 | 工具 / 脚本 |
| :--- | :--- |
| 源片与成片元数据探测 | `python3 scripts/run_mediakit.py <receipt.json> video probe-video-metadata ...` 或 `audio probe-audio-metadata ...`；本地文件不支持或缺少字段时使用 `ffprobe` |
| 缺失语音文本与时间戳 | `python3 scripts/run_mediakit.py <receipt.json> video asr-subtitles ...`；优先复用已有且与源片匹配的转写结果 |
| 非语音音频理解与抽帧 | `python3 scripts/run_mediakit.py <receipt.json> video video-understand-router ...`、`video extract-frames`（或本地 `ffmpeg` 抽帧） |
| 异步任务轮询 | `python3 scripts/run_mediakit.py <receipt.json> shared query-task --task-id <id> --poll-complete --max-poll-timeout-seconds 60` |
| 切点映射、字幕转换、切点预检、滤镜编排、加锁编码、成片校验 | `python3 scripts/talking_head.py`（子命令：`map`、`captions`、`inspect`、`filtergraph`、`encode`、`verify`） |
| 模板与音频资源检索及获取 | `python3 scripts/list_resource.py`（查内置静态资源库）、`python3 scripts/fetch_resource.py`（优先取内置模板副本） |
| 模板字体冻结与校验 | `python3 scripts/hyperframes_fonts.py freeze / verify` |
| HyperFrames 动效本地渲染与验收 | `python3 scripts/hyperframe_helper.py render`（底层复用本地 `hyperframes@0.8.26` CLI，内部通过 `scripts/review_upload.py` 探测 Node 路径；透明叠加默认 `.webm`，不透明全屏卡默认 `.mp4`） |
| 可选新配音按句/整轨拼接与校验 | 按 [SeedAudio 配音规范](references/seed-audio.md) 调用 `text_to_audio_plus` / `audio_to_audio_plus` / `voice_clone` 产出 WAV，再经 `python3 scripts/narration.py build / verify` 绑定校验 |
| 审图拼图与说明 | `inspect`、`verify` 与 `hyperframe_helper.py render` 在本地生成拼图文件，直接返回本地路径 `review_images` 及 `review_instructions` 审查说明 |

首次调用前先阅读 [执行与脚本契约](references/execution.md)。仅检查当前任务所需的工具和参数契约。

## 审图流程与两轮修订预算

所有视觉检查（源片核查、`inspect` 切点预检、预览与动效核查、`verify` 成片终审）均基于工具返回的本地 `review_images` 拼图路径与 `review_instructions` 检查清单执行：

- **分批查看**：每批最多审查 **4 张拼图**，或最多 **2 张细节/局部放大图**。按工具返回的 `batches` 顺序逐批查看完所有图片，每批审完立即将文字观察结论写入任务本地审查记录，未变动的图片不重复查看。
- **两轮质检修订上限**：每个输出视频从首次实际媒体预览或候选成片算起，最多允许 **2 轮**质检与修订。第 1 轮汇总画面、字幕、声音与动效问题做一次集中修订；第 2 轮复核修订后的候选并仅做最终定向修补。
- **达上限收口**：第 2 轮结束后停止新的质量驱动重做与重编码，直接交付当前最优且通过技术校验的成片，并将仍未解决的缺陷或未执行检查如实分项说明。

## 核心流程

### 1. 明确交付目标与素材清单

1. **待剪辑视频素材门禁**：本技能用于剪辑与包装已有视频素材。当任务要求剪辑视频或制定针对具体素材的剪辑方案，但未提供完整的待剪辑视频文件（例如仅提供口播稿或纯文本）时，立即停止配音、字幕与合成，说明本技能的作用是对已有视频进行剪辑、无法仅通过口播稿完成剪辑，并提示补充完整的待剪辑视频文件后再继续。已提供视频文件但无音轨或音轨损坏时：若需保留原声口播，停止处理并提示补充带可用音轨的视频或同步录音；若明确要求配新旁白（如无声演示/录屏视频配口播），进入可选新配音分支。纯文字通用咨询或发布前风险核查请求直接按要求文字作答。
2. **输出格式用户优先**：提供完整视频素材后，明确指定交付形态（剪辑方案 / 局部修订 / 完整成片）、分辨率、画幅比例、语言或字幕格式时，优先遵循指定要求；未指定时默认交付与源片同规格的完整 MP4 成片。仅修改字幕或动效时保持已确认的口播时间轴不变。
3. 在选段前单独记录完整输入视频清单 `input-manifest.json`（按输入顺序标注必用项 `required: true`），传给 `talking_head.py map --input-manifest` 校验，确保所有必用素材均被覆盖。
4. 未指定输出规格时保留源片可用分辨率与帧率（例如 720p 源片保持 720p 并按该尺寸生成包装）。

### 2. 确定口播结构与时间映射

1. 以转写句级时码为语义锚点选段（有词级时码时结合词级，无词级时仅在疑似口吃或需精修切口的单句时间窗内做局部能量定位）：保留主语、数据、单位、否定词、限定条件、问答对应及句间自然换气，连续无口误段落整段留用；仅在准备动作、句首重复口吃、连续多遍同义重说录次与异常长停顿处下刀；正常语义边界存疑时宁留勿切，确保字幕与剪后实际发声逐句对应。
2. 明确片头与正文顺序：有片头要求时默认置于首段口播之前，仅在明确要求预告片头（teaser）时将口播金句前置。
3. 锁定保留口播并生成 `source-output-map.json` 后，再绑定字幕、画中画、动效与音效的最终输出时刻。结构发生变动后必须重跑 `map` 与 `captions`。详见 [口播选段与时间映射](references/speech-and-timing.md)。

### 3. 画面分工与动效包装

| 观众信息任务 | 画面处理策略 |
| :--- | :--- |
| 听清主讲人观点、立场、限定条件或结论 | 保留主讲人或访谈机位，按需叠加标题、人名条或重点标签 |
| 核对实物、操作、文档或结果证据 | 使用提供的证据素材做画中画、切镜或分屏，留足面积与停留时间，并保持活体口播小窗音画同步 |
| 理解流程、关系或对比 | 使用图示、演示或同尺对比画面，随口播节点揭示变化并稳定停留 |
| 人物后方层次图形 | 保留原底图，将动效置于底图与同步动态前景遮罩之间，验证遮挡边缘与 Alpha 稳定性 |

原片自带的产品参数、数据图卡与新闻大标题须原样清晰保留，通过错时或移位避让新增包装，不对原画执行模糊、马赛克或字幕擦除。需要设计感动效（片头/片尾、人名条、章节卡、重点贴纸、转场）时，先通过 `list_resource.py` 与 `fetch_resource.py` 获取内置模板副本，冻结字体后通过 `hyperframe_helper.py render` 本地渲染，审图确认后再经 FFmpeg 合成。常规口播字幕统一由 `talking_head.py captions` 生成烧录。详见 [画面构图与字幕](references/visual-and-captions.md)、[本地资源与模板检索](references/resources.md) 与 [HyperFrames 本地动效生产](references/hyperframes.md)。

### 4. 构建、校验与交付流水线

1. **建立映射**：整理切点计划并运行 `talking_head.py map PLAN --input-manifest INPUTS --work WORK`，产出帧精确的 `source-output-map.json`。
2. **字幕映射**：原声口播运行 `talking_head.py captions MAP CUES --work WORK` 从源时钟生成输出时钟 SRT/ASS（可直接传入或基于 `asr-result.json` 纠错改写，句尾轻度静音余量自动贴合切点；若回执出现跨句串行 `warnings`，须先修正切点或字幕源时码）；新配音输出时钟字幕附加 `--output-clock`。
3. **切点预检**：运行 `talking_head.py inspect MAP --work WORK`，按返回的 `review_images`、`warnings`（连续发声区切口提示）与 `review_instructions` 检查每个切点的首/中/尾帧与起收刀边界，替换闭眼、截口或半句误切后再编码。
4. **滤镜合成与编码**：运行 `talking_head.py filtergraph MAP`（画中画、动效、BGM、转场通过 `--extra-graph` 接入）并执行 `encode --preview` 检查实际画面、字幕与动效停留，确认预算后全量编码。混音与素材规范见 [声音、素材与交付](references/sound-and-delivery.md)，多源并行调度见 [依赖调度与预算](references/scheduling.md)。
5. **成片校验与交付**：运行 `talking_head.py verify MAP OUTPUT --work WORK --captions "$WORK/captions.json"`（新配音替换原声任务附加 `--skip-audio --narration RECEIPT`），在两轮预算内按返回的拼图本地路径、`warnings` 与审查说明完成首尾帧、切点、字幕与音画同步复核。交付真实成片路径/链接，并将技术校验、视觉审图、听感核查及未完成项分项记录。
