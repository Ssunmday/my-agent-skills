# 标注格式（annotation.json）字段参考

供 `srt-whiteboard-animation` 执行标注步骤时查阅。标注文件与源图同名：`foo.png` ↔ `foo.annotation.json`。

## 顶层字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `sceneId` | string | 是 | 场景标识，如 `scene-01` |
| `canvas.width` | int | 是 | 必须等于源图像素宽度 |
| `canvas.height` | int | 是 | 必须等于源图像素高度 |
| `storyBasis` | string | 是 | 该幕字幕的事件摘要（中文） |
| `sceneDurationMs` | int | 是 | 该幕总时长，来自 `parse_srt.py` 的 `scenes[].sceneDurationMs` |
| `elements` | array | 是 | 绘制模块列表，按 `sequence` 排序 |

## elements[] 字段

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `id` | string | 是 | 模块英文短标识 |
| `label` | string | 是 | 模块中文名称（预览图与预览台显示） |
| `sequence` | int | 是 | 从 1 起连续，反映字幕事件先后 |
| `narrativeRole` | string | 是 | 中文说明其在字幕中的叙事作用 |
| `subtitle` | string | 是 | 该区域对应的 SRT 字幕文本 |
| `type` | string | 是 | `structure` / `character` / `object` / `reaction` 等 |
| `region` | object | 是 | `{x, y, width, height}`，原图整数像素，原点左上角 |
| `reveal.direction` | string | 是 | 仅预览台矩形代理使用；`top_to_bottom` / `bottom_to_top` / `left_to_right` / `right_to_left` |
| `reveal.startMs` | int | 是 | 该模块开始作画的时刻 |
| `reveal.durationMs` | int | 是 | 作画时长 = 结束 − 开始；按 ink:color = 2:1 切分 |
| `reveal.maskPaddingPx` | int | 否 | 掩码外扩像素，默认 22 |
| `reveal.protectedRegions` | array | 否 | 需延后显示的子区域，与 `region` 同坐标系 |
| `handPath.start` | [int,int] | 是 | 预览台笔尖演示起点 |
| `handPath.end` | [int,int] | 是 | 预览台笔尖演示终点 |
| `handPath.easing` | string | 否 | 默认 `easeInOut` |

## 排序原则

按「场景铺垫 → 关键人物/物体 → 动作冲突或变化 → 反应/结果」的中文叙事语义排序，**不要**按从左到右、从上到下或视觉显眼程度排。

## 时序约束

同一幕内 `startMs` 应**不重叠**（stream 是一支笔在动）：

```text
element[n].startMs >= element[n-1].startMs + element[n-1].durationMs
```

可在相邻区域间加 100–300ms 呼吸。所有区域结束后，渲染器自动补到 `sceneDurationMs`，并保证结尾至少停留 0.5s 完整原图。

## 完整示例

```json
{
  "sceneId": "scene-01",
  "canvas": { "width": 1672, "height": 941 },
  "storyBasis": "小猴在猴子山上拿着香蕉，大猴抢走香蕉，孩子们在旁观看。",
  "sceneDurationMs": 9000,
  "elements": [
    {
      "id": "rockery",
      "label": "猴子山场景",
      "sequence": 1,
      "narrativeRole": "故事的场景铺垫",
      "subtitle": "小猴子坐在猴子山顶，手里拿着香蕉。",
      "type": "structure",
      "region": { "x": 20, "y": 120, "width": 540, "height": 780 },
      "reveal": {
        "direction": "top_to_bottom",
        "startMs": 300,
        "durationMs": 2600,
        "maskPaddingPx": 22,
        "protectedRegions": []
      },
      "handPath": { "start": [290, 130], "end": [290, 890], "easing": "easeInOut" }
    },
    {
      "id": "big-monkey",
      "label": "抢香蕉的大猴",
      "sequence": 2,
      "narrativeRole": "动作冲突",
      "subtitle": "一只大猴子冲过来抢走了香蕉。",
      "type": "character",
      "region": { "x": 560, "y": 200, "width": 480, "height": 640 },
      "reveal": {
        "direction": "left_to_right",
        "startMs": 3000,
        "durationMs": 2400,
        "maskPaddingPx": 22,
        "protectedRegions": [{ "x": 860, "y": 520, "width": 160, "height": 200 }]
      },
      "handPath": { "start": [570, 210], "end": [1030, 830], "easing": "easeInOut" }
    }
  ]
}
```
