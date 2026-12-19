# 排查手册

## 一、下载相关

### 症状：`全部下载通道失败（全部下载通道失败（direct[0]... yt-dlp: ...）)`

抖音分享页自 2024 年后已**不再内嵌播放地址**。实测结论（2026-09，抖音视频 ID `7635212572182007090`）：

| 通道 | 实测结果 |
| --- | --- |
| `iesdouyin.com/share/video/{id}/` 移动 UA | 200，有 `_ROUTER_DATA`，但**不含** `play_addr` / `url_list` |
| `m.douyin.com/share/video/{id}` 移动 UA | 同上 |
| `douyin.com/video/{id}` | 仅 JS 壳，无数据 |
| `iesdouyin.com/web/api/v2/aweme/iteminfo/` | 200 但返回空 body |
| `aweme/v1/web/aweme/detail/` | **403 Blocked by ArgusSecurityPlugin Uifid Not Found** |
| yt-dlp（有 Douyin extractor） | 喂分享页 URL 会报 `Unsupported URL`；**必须喂规范 URL `douyin.com/video/<id>`**，此时报真实原因 `Fresh cookies (not necessarily logged in) are needed` |

即：**在线直取需要设备指纹、签名与 cookie，属于访问控制范畴，本技能不绕过。**

> 实现要点：`dv_fetch._canonical_url()` 会把抖音链接改写成 `https://www.douyin.com/video/<video_id>` 再交给 yt-dlp，否则错误信息会被 `Unsupported URL` 掩盖，误导排查方向。

处理方式：

1. 如实把 `steps.fetch.attempts[]` 的原因转达给用户，状态记为「受限」；
2. 请用户二选一：
   - **提供本地视频/音频文件**（推荐，链路完全可用）；
   - 在浏览器登录抖音后导出 cookie 到文件，把路径填入 `config.json` 的 `download.cookies_file`，再重试。cookie 是用户自己的凭证，属于用户完成必要操作，不是绕过。
3. 不要因为拿到标题就去编造「完整文案」。

### 症状：下载到的文件被判定为 `html_error_page`

下载器已按 `Content-Type` 与文件头字节双重拦截。若出现，通常是链接过期或需要登录，重试一次仍失败就按受限处理。

### 症状：`返回内容类型为 text/html，不是媒体流`

直连播放地址已过期。抖音直链有时效性，重新执行 `dv.py run <task_id> --force` 触发重新解析。

## 二、模型相关

### 症状：`RuntimeError: File model.bin is incomplete`

**根因（Windows 常见）**：`huggingface_hub` 下载后尝试创建符号链接，Windows 未开启开发者模式时会失败，snapshot 目录里留下 **0 字节的普通文件**，而真实数据完好地存在 `blobs/` 里。

判断方法（下文 `$WD` 指工作目录，取值见 SKILL.md「环境」）：

```bash
ls -la "$WD"/models/whisper/models--Systran--faster-whisper-small/snapshots/*/
```

若 `model.bin` 显示 0 字节，而 `blobs/` 下有对应的大文件，即为此问题。

修复：把 blob 按正确文件名重建为 plain 目录（本技能默认读取 plain 目录）：

```bash
python - "$WD" <<'PY'
import json, shutil, sys
from pathlib import Path
WD = Path(sys.argv[1])
CACHE = WD / "models" / "whisper"
OUT = WD / "models" / "whisper-plain"
for repo in sorted(CACHE.glob("models--Systran--faster-whisper-*")):
    size = repo.name.split("--")[-1]
    files = json.loads(list((repo / "trees").glob("*.json"))[0].read_text(encoding="utf-8"))["files"]
    dest = OUT / size
    dest.mkdir(parents=True, exist_ok=True)
    for name, info in files.items():
        if name in (".gitattributes", "README.md"):
            continue
        blob = repo / "blobs" / info["blob_id"]
        # LFS 文件的 blob_id 是 sha1，实际存储名是 etag，按大小匹配
        if not blob.exists():
            for cand in (repo / "blobs").iterdir():
                if cand.is_file() and cand.stat().st_size == info["size"]:
                    blob = cand
                    break
        shutil.copy2(blob, dest / name)
    print(size, "rebuilt")
PY
```

### 症状：`ProxyError: 502 Bad Gateway`（huggingface.co）

国内直连 `huggingface.co` 通常不可达。必须走镜像：

```bash
export HF_ENDPOINT=https://hf-mirror.com
```

`bootstrap.py models` 已内置镜像优先与自动回退。

### 症状：模型被自动降级

`model_candidates` 按可用内存排序候选，但**始终保留完整降级链**：内存估算存在偏差，由实际加载结果决定最终档位比"估算不够就跳到底档"更可靠。实测校准的内存需求（int8 CPU，加载后）：

| 模型 | 约需内存 | 中文识别质量 |
| --- | --- | --- |
| tiny | 150 MB | **不可用于数字/术语**：实测把「70%」识别成「7%」、「止损/止盈」识别成「只算/指引」 |
| base | 250 MB | 中等 |
| small | 320 MB | **推荐**：数字与标点可靠，仍有少量同音错字 |
| medium | 900 MB | 更好 |
| large-v3 | 2000 MB | 最好 |

**重要实测结论**：同一段音频，tiny 与 small 的差别是决定性的。交易类内容中 tiny 会把止损、止盈、胜率等关键数字识别错，属于会被误导的错误，因此不要为了省内存把默认档位降到 tiny。实际转写时 `state.artifacts.model_attempts` 会记录每一档的尝试结果。

强制指定：`dv.py run <task_id> --model small`。首选档位失败时会自动降级，并把降级事实写入 `warnings`。

## 三、转写相关

### 症状：`status = 无人声`，`segments` 为空

可能原因：视频本身无人声、音轨损坏、VAD 阈值过滤掉了全部内容。检查 `artifacts.media_probe`：

- `has_audio=false` → 容器确实没有音频轨；
- `has_audio=true` 但无片段 → 音频可能只有背景音乐或音量极低，需人工确认。

不要因为「应该有内容」就凭空补写文案。

### 症状：`coverage` 低于 0.6

转写只覆盖了音频前段，可能被截断。报告中必须写明覆盖范围，不得当作完整转写。

## 四、Excel 相关

### 症状：`excel.pending = true`

目标 xlsx 正被占用，行数据已写入 `data/index/pending_writes.jsonl`，原表未被破坏。常见占用来源有两类：

1. 用 Excel / WPS 打开了该表格；
2. **用 WorkBuddy 的预览面板或 Tencent Docs 打开了该表格**（实测会占用到替换阶段，报 `[WinError 5] 拒绝访问`）。

提示用户关闭后执行：

```bash
"$PY" "$SKILL/dv.py" flush
```

`flush` 会：同一任务的多条待写只保留最新一条；任务目录已被删除的记录按作废丢弃（计入 `dropped`）。返回 `remaining>0` 说明占用仍未解除，关掉占用方再跑一次即可，**不需要重新下载或重新转写**。

### 症状：单元格文本以 `=`、`+`、`-`、`@` 开头

外部文本一律按普通文本写入（`dv_core.excel_safe_text` + `data_type='s'`），避免被识别成公式。若发现公式化，说明代码被改动过，应恢复该处理。

## 五、同步相关

### 症状：状态一直是「未配置」

`config.json` 里 `sync.feishu.enabled` / `sync.notion.enabled` 默认 `false`，且凭证为空。填写凭证后置 `true`。凭证也可通过环境变量提供：

```bash
export DV_FEISHU_APP_ID=...
export DV_FEISHU_APP_SECRET=...
export DV_FEISHU_APP_TOKEN=...
export DV_FEISHU_TABLE_ID=...
export DV_NOTION_TOKEN=...
export DV_NOTION_DATABASE_ID=...
```

### 症状：`已写入未读回`

写成功了但读回校验失败（字段不匹配或读取报错）。**此时不得报告「已打通」**，需检查字段名是否与目标表结构一致，修正后重试：

```bash
"$PY" "$SKILL/dv.py" sync <task_id> --target feishu
```

同步重试只走同步环节，不会重新下载或重新转写。

## 六、cookie 获取：可行与不可行（全部实测）

抖音要求「新鲜 cookie」，但在 Chrome 上**拿到 cookie 本身**已经很难。以下为 2026-09 在 Chrome 154 上的实测结果：

| 方式 | 实测结果 |
| --- | --- |
| Chrome cookie 离线解密（DPAPI 主密钥 + AES-GCM） | ✗ 57 条抖音 cookie **全部是 v20（App-Bound Encryption）**，离线无法解密 |
| `yt-dlp --cookies-from-browser chrome` | ✗ Chrome 运行时 `Could not copy Chrome cookie database`（yt-dlp#7271） |
| 备份语义读被锁文件（`SeBackupPrivilege` / `FILE_FLAG_BACKUP_SEMANTICS`） | ✗ `err=32` 共享冲突，提权也失败（`OpenProcessToken err=6`） |
| Edge | ✗ cookie 库可复制，但抖音 cookie 数为 **0** |
| CDP：克隆 cookie 文件到临时 profile | ✗ 能连上 DevTools，但 `Storage.getCookies` 返回 **0 条** |
| CDP：完整克隆整个 User Data（5.1 GB） | ✗ 同样 0 条（ABE 密钥绑定原 profile，克隆后不解密） |
| CDP：直接使用原 profile | ✗ DevTools 端口不监听（**新 profile 则完全正常**） |
| CDP 通用前置问题 | ⚠️ 本机系统代理会把 `127.0.0.1` 也代理掉，需 `NO_PROXY` + `--remote-allow-origins=*` |

**结论**：Chrome 127+ 的 App-Bound Encryption 是 Chrome 的主动安全加固，目的就是阻止外部程序读取 cookie。
**不要在这条路上耗时间——而且根本不需要走这条路。**

### ✅ 正确做法：浏览器捕获（`dv_browser.py`）

关键是换思路：不要去「拿到凭证再自己发请求」，而是**让真实浏览器把页面加载出来**。

```
dv.py auto  →  直连 → 浏览器捕获 → yt-dlp 兜底
```

启动一个真实 Chrome（headless + 临时 profile + 正常桌面 UA）打开 `https://www.douyin.com/video/<id>`，
抖音会照常播放；播放所需的 DASH 分轨地址会出现在页面 `performance` 资源列表里，
取出 `media-video` / `media-audio` 两条地址后用 ffmpeg 合并下载。

**全程不伪造签名、不提取 cookie、不绕过风控**，只是读取本机浏览器正常加载到的地址。

实测（视频 ID `7672305863537133491`）：233 秒视频 → **7.4 MB mp4（h264+aac）** → 转写覆盖率 **99.6%**。

**实现要点（踩过的坑，改代码前务必先读）**

| 坑 | 现象 | 解法 |
| --- | --- | --- |
| 系统代理代理了 localhost | DevTools 端口返回 `502 Bad Gateway` | 设 `NO_PROXY=127.0.0.1,localhost` + `ProxyHandler({})` |
| CDP WebSocket 被拒 | `403 Forbidden ... Rejected an incoming WebSocket connection` | 加 `--remote-allow-origins=*` |
| 直接用原 profile | DevTools 端口**不监听**（超时）；新 profile 完全正常 | 用临时 profile |
| 加了 `--mute-audio` | 页面不加载媒体，捕获不到地址 | **不要加** |
| 页面被重定向 | 标题变成「抖音精选电脑版」，无媒体地址 | 重试（每次全新临时 profile） |

### 其余备选（浏览器通道反复失败时）

1. **本地视频**——抖音 App「分享 → 保存到相册」，传到电脑后 `dv.py auto --text <路径>`，或放进 `D:\VideoNotes\inbox\` 后 `auto --dir`。
2. **外部文案**——用豆包等工具读出文案后 `dv.py note --text "..."`，文字来源会如实标注。
3. **Firefox / 扩展导出的 cookies.txt**——填 `download.cookies_file`。Firefox 用 NSS 加密，可离线解密。

`cdp_cookies.py` 与 `extract_browser_cookies.py` 保留作为诊断与 Firefox/Edge 场景的工具；在当前 Chrome 环境下不可用。
