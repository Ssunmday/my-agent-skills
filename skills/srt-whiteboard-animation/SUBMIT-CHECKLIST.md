# 提交到 WorkBuddy 开放平台的自检清单

本文件用于上架前的逐条核对。规范来源：<https://open.workbuddy.cn/docs/skill>。

## 一、包体与上传限制

| 项目 | 平台要求 | 本包状态 |
|---|---|---|
| 技能包格式 | 仅支持 `.zip` | 交付 `srt-whiteboard-animation.zip` ✅ |
| 技能包体积 | ≤ **3MB** | 约 2.2MB ✅（已剔除示例 MP4/GIF，示例图已压缩） |
| 包内入口 | 必须存在 `SKILL.md` | ✅ 位于包根目录 |
| 打包层级 | 打开 zip 后第一层应为技能目录 | ✅ 见下方目录树 |

> ⚠️ 示例成片（MP4 / GIF）体积达 12MB，远超 3MB 上限，因此**不随包分发**。README 已注明可用包内线稿与标注现场渲染出成片。

## 二、SKILL.md frontmatter 字段

规范中 **必填** 的字段（`是`）逐项核对：

| 字段 | 必填 | 本包取值 | 状态 |
|---|---|---|---|
| `name` | 否 | `srt-whiteboard-animation` | ✅ |
| `description` | **是** | 含用途 + 触发词（"触发词：SRT 白板动画…"） | ✅ |
| `description_zh` | **是** | 中文介绍 | ✅ |
| `description_en` | **是** | 英文介绍 | ✅ |
| `version` | **是** | `1.0.0` | ✅ |
| `author` | **是** | 江哥是老登啊 | ✅ |
| `display_name` | — | SRT 白板动画 | ✅ |
| `display_name_en` | — | SRT Whiteboard Animation | ✅ |
| `category` | — | `design` | ✅ |
| `allowed-tools` | 否 | 未声明（默认全量），脚本由 Bash 调用 | ✅ |
| `disable-model-invocation` | 否 | 未声明（AI 可自动触发） | ✅ |
| `user-invocable` | 否 | 未声明（菜单可见） | ✅ |

## 三、目录结构

规范要求 `{skill-name}/` 下 `SKILL.md` 必须，`references/` `scripts/` `templates/` 可选。本包结构：

```text
srt-whiteboard-animation/          # zip 内第一层
├── SKILL.md                       # ★ 必须，含 YAML frontmatter + 指令正文
├── README.md                      # 说明文档
├── LICENSE                        # MIT（源仓库为 MIT，随包保留）
├── .gitignore
├── assets/
│   ├── drawing-hand.png           # 笔尖/手部素材
│   ├── icon.png                   # 512×512 市场头像
│   └── preview.html               # 本地预览台
├── examples/                      # 演示素材（轻量）
│   ├── demo.srt
│   ├── scene-01-monkey-mountain.png
│   └── scene-01-monkey-mountain-banana.annotation.json
├── references/                    # 参考资料
│   ├── annotation-format.md
│   └── visual-spec.md
└── scripts/                       # 可执行脚本
    ├── parse_srt.py
    ├── render_annotation_preview.py
    ├── render_stream_whiteboard.py
    ├── merge_scenes.py
    ├── stream_render.py
    └── prepare_env.py
```

## 四、平台头像（在开放平台后台上传，非包内强制）

| 项目 | 平台要求 | 本包素材 |
|---|---|---|
| 尺寸 | 512×512px | `assets/icon.png` = 512×512 ✅ |
| 体积 | ≤ 500KB | 212KB ✅ |
| 格式 | 仅 JPG / PNG | PNG ✅ |

## 五、SKILL.md 正文质量（AI 审核与人工抽检关注点）

- [x] **触发条件明确**：`description` 与「何时使用」都写清触发词与典型用户说法。
- [x] **步骤可执行**：7 步工作流，每步给出具体脚本与命令、停止确认点。
- [x] **脚本契约清晰**：每个脚本的入参、输出（`OUTPUT=` / `ENV_PY=` 约定）都在正文说明。
- [x] **无占位符 / 无 TODO**：正文无 `xxx`、`<待补>` 等未完成标记。
- [x] **语言一致**：全中文正文 + frontmatter 中英双语字段。
- [x] **无夸大宣传**：不承诺生成能力之外的产物（视频由本地脚本渲染，非模型生成）。

## 六、安全与合规

- [x] **无网络访问**：全部脚本为本地图像/视频处理，不发起任何网络请求、不上传数据。
- [x] **无凭证需求**：不需要 API Key、Token、账号密码，无 `.env` / 密钥文件。
- [x] **依赖可复现**：依赖集中在 `scripts/prepare_env.py`，安装到包内 `.venv`，不污染系统环境。
- [x] **写入范围受限**：仅在用户项目目录与包内 `.venv` 读写；不改动系统目录、不修改注册表、不设置开机启动。
- [x] **无危险操作**：不执行删除用户文件、不调用 `sudo`、不下载可执行文件。
- [x] **许可证合规**：源项目为 MIT License，本包保留原始 `LICENSE` 与作者署名。
- [x] **内容合规**：不涉及政治敏感、色情暴力、金融荐股等内容；示例为中性动物/儿童插画。

## 七、本地跑通验证记录（实测）

| 步骤 | 命令 | 结果 |
|---|---|---|
| 1. 解析字幕出分镜 | `parse_srt.py examples/demo.srt` | ✅ 6 条字幕 → 2 幕建议分镜 |
| 2. 依赖环境 | `prepare_env.py` | ✅ 自动建 `.venv` 并装齐 4 个依赖，输出 `ENV_PY=…` |
| 3. 区域编号预览图 | `render_annotation_preview.py` | ✅ 生成含中文标签/编号/方向箭头的检查图 |
| 4. 渲染单幕 | `render_stream_whiteboard.py … --total-ms 9000` | ✅ H.264 / 1080×600 / 60fps / ~9s / 1.28MB |
| 5. 多幕合并 | `merge_scenes.py --inputs a.mp4 b.mp4 --output final.mp4` | ✅ 两段 9s → 1080 帧 / 18.00s，衔接正确 |
| 6. 中文路径渲染 | 项目目录 `assets/whiteboard/猴子山抢香蕉/` | ✅ 连续 3 次稳定成功 |
| 7. 帧质检 | 抽取 0s / 4.5s / 8.5s | ✅ 首帧干净底色、中段笔尖可见、末帧完整原图 |
| 8. zip 解压复跑 | 解压到干净目录重跑全流程 | ✅ 第一层为 `srt-whiteboard-animation/`，全链路通过 |

### 本次为「跑通」修复的真实缺陷

| 文件 | 问题 | 修复 |
|---|---|---|
| `scripts/merge_scenes.py` | 多幕合并报 `ArgumentError ... returned 22`。真因是**每段 MP4 的 PTS 都从 0 重来**，连续 encode 导致输出流 DTS 非单调被 libav 拒绝（错误信息带文件名，极易误判为中文路径问题） | 为每帧重写 `frame.pts = offset + idx` 保持全局单调；时基显式取 `Fraction(1, fps)`（`ostream.time_base` 首次 encode 前为 `None`，不能直接用） |
| `scripts/stream_render.py` | Windows 上 `cv2.VideoWriter.release()` 后句柄/落盘有延迟，偶发 `FileNotFoundError` 读不到 raw mp4 | 新增 `_wait_for_readable()`，转码前等待并可重试；PyAV 路径统一走 `_fs_path()` |
| `scripts/render_annotation_preview.py` | 字体硬编码 `C:/Windows/Fonts/msyh.ttc`，非 Windows 直接崩 | 改为跨平台字体候选列表 + Pillow 内置字体兜底 |
| `scripts/prepare_env.py` | 个别环境 `ensurepip` 未落盘；子进程继承外部 `PYTHONPATH` 可能串环境 | 补 `ensurepip --upgrade`；子进程清理 `PYTHONPATH/PYTHONHOME/VIRTUAL_ENV` |

## 八、提交时需要在平台后台补充/确认的信息

包体本身不含这些，但上架流程会要求：

1. **市场展示名称**：SRT 白板动画
2. **市场展示分类**：最多选 3 个（建议 设计 / 效率）
3. **版本号**：1.0.0（与 frontmatter 一致）
4. **头像**：上传 `assets/icon.png`
5. **分发范围**：WorkBuddy 市场（公开）/ 企业市场，按需勾选
6. **开发者资质**：需先完成个人或企业实名认证

> 审核方式：安全扫描 + AI 审核 + 人工抽检。若上传后解析失败，按「技能基础结构」「子资源目录说明」定位，或邮件 `openworkbuddy@tencent.com`。
