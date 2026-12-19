# HyperFrames 本地动效生产

用于口播场景中明确需要的设计感标题、人名条、章节卡、片头/片尾、重点贴纸、图示覆盖层或转场。动效全部在本地渲染并完成技术与视觉验收，再通过 FFmpeg 与主口播合层。

## 1. 检索与获取内置模板

优先检索内置静态资源库与模板目录（详见 [本地资源与模板检索](resources.md)）：

```bash
python3 scripts/list_resource.py --types hyperframe --tags talking-head --limit 20
python3 scripts/fetch_resource.py --type hyperframe --id "$TEMPLATE_ID" --out "$WORK/hf-$TEMPLATE_ID"
```

- `fetch_resource.py` 会优先从内置 `assets/hyperframes/templates/` 拷贝独立工作副本，避免修改原模板。
- 适配前先阅读工作副本中的 `props.schema.json`、`props.js` 或 `props.html`，按口播文案、画幅与时长修改参数；不得保留模板示例文字或示例照片。

## 2. 字体冻结与校验

在修改模板文案与样式前先冻结字体基线，渲染前自动复核：

```bash
python3 scripts/hyperframes_fonts.py freeze "$WORK/hf-$TEMPLATE_ID" \
  --manifest "$WORK/hf-$TEMPLATE_ID/fonts-manifest.json"
python3 scripts/hyperframes_fonts.py verify "$WORK/hf-$TEMPLATE_ID" \
  --manifest "$WORK/hf-$TEMPLATE_ID/fonts-manifest.json"
```

- 模板中加载原始媒体（视频/音频/图片）须先设置 `crossOrigin="anonymous"` 并使用 CORS，禁止 `file://` 或 `no-cors` 降级。

## 3. 本地渲染与技术验收

统一通过 `scripts/hyperframe_helper.py render` 完成本地官方 `hyperframes@0.8.26` CLI 渲染、媒体探测、Alpha 实帧校验与生成本地审图拼图：

```bash
# 透明叠加层（人名条、重点贴纸、角标等，默认输出透明 WebM）
python3 scripts/hyperframe_helper.py render "$WORK/hf-nameplate" \
  --out "$WORK/nameplate.webm" --alpha --fps 30

# 不透明全屏卡（片头、章节卡、片尾等，默认输出 MP4）
python3 scripts/hyperframe_helper.py render "$WORK/hf-intro" \
  --out "$WORK/intro.mp4" --fps 30
```

- 脚本内置单机文件锁（一次运行一个本地渲染任务），自动探测系统或缓存目录（`~/.cache/db-talking-head-hyperframes`）的 `hyperframes` CLI；若缺失则自动执行 `npm install --prefix <tools_dir> hyperframes@0.8.26` 并透传 `HYPERFRAMES_BROWSER_PATH`、`HYPERFRAMES_NO_UPDATE_CHECK=1`、`HYPERFRAMES_NO_TELEMETRY=1`。
- 启用 `--alpha` 时会自动执行 `libvpx-vp9` / `alphaextract` 实帧像素校验，拦截缺少 Alpha 或全透明空帧；同时将入场/稳态/退场 4 个关键帧叠加灰白棋盘格拼成本地审图。
- 根据返回的 `review_images` 本地拼图路径与 `review_instructions` 检查文字完整性、换行、字形与透明边缘（计入单输出 2 轮质检修订预算）。

## 4. 合入主口播视频

- **全屏插入（片头/章节卡/片尾）**：直接作为 `source` cut 写入 `plan.json` 参与 `talking_head.py map`；若片头位于首个 cut，须显式传 `--width`/`--height`/`--fps` 锁定主片规格。
- **透明叠加（人名条/贴纸/数据卡）**：通过 `talking_head.py filtergraph --extra-input` 与 `--extra-graph` 复位局部时间戳并按 `source-output-map.json` 输出锚点叠加，确保不改变主片总时长、不引入重复人声。
- 多个动效产物合成前可用 `python3 scripts/hyperframe_helper.py check-ready MANIFEST` 核对文件与哈希完整性。
