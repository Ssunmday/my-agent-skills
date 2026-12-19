# 本地资源与模板检索

本技能已内置静态资源库快照（`assets/resources/`）以及全部 HyperFrames 模板工程副本（`assets/hyperframes/templates/`）。

## 1. 查询可用资源

```bash
# 查询口播适用的 HyperFrames 动效模板
python3 scripts/list_resource.py --types hyperframe --tags talking-head --limit 20

# 查询标题、金句或转场模板
python3 scripts/list_resource.py --types hyperframe --tags title,quote,transition --limit 20

# 查询 BGM 或音效
python3 scripts/list_resource.py --types bgm --keyword 轻快 --limit 10
python3 scripts/list_resource.py --types sound_effect --keyword 转场 --limit 10
```

- `--types` 支持：`hyperframe`、`bgm`、`sound_effect`、`font`、`word_art`、`transition`、`lut`、`effect`、`enter_animation`、`out_animation`、`loop_animation`。
- 返回结果包含资源 `id`、`name`、`description`、`tags` 与分页游标 `next_offset`。

## 2. 获取资源工作副本

```bash
# 获取内置 HyperFrames 模板到任务目录（零网络依赖，原子拷贝）
python3 scripts/fetch_resource.py --type hyperframe --id "$TEMPLATE_ID" --out "$WORK/hf-$TEMPLATE_ID"

# 获取 BGM 或音效到本地文件
python3 scripts/fetch_resource.py --type bgm --id "$BGM_ID" --out "$WORK/bgm.mp3"
```

- 获取成功后会输出 `.resource.json` 回执（包含 `output_path`、`props_files`、`source_origin` 与文件 SHA-256）；同一身份重复执行自动幂等复用。
- 若静态目录中无匹配 BGM 且需求允许生成纯音乐，可使用豆包侧 `text_to_music` 生成伴奏作为补充。
