# 白底卡片铭牌（nameplate-white-card）

卡片横向擦入，色条生长，姓名与职务依次浮现。适用于访谈、课程、企业介绍。

![预览](preview.png)

- 1920 × 1080 / 30 fps / 4.8 秒 / 透明背景；默认约 1.1–4.2 秒为完整阅读停留。
- 单独复制本目录即可使用；运行资源均在目录内，无 CDN 依赖。
- 原始布局与动效：[Hyperframes 官方源码](https://github.com/heygen-com/hyperframes/blob/7862e271d16baa9052c78d3b85535ebc725cd136/registry/blocks/lt-clean-bar/lt-clean-bar.html)；来源、改动和第三方授权见 [SOURCE.md](SOURCE.md)。

## 预览和打包

在 `hyperframe/` 执行：

```bash
npm ci
npm run serve
# 打开终端打印的素材库地址，可播放、拖动进度、切换背景。
npm run preview -- text/nameplate-white-card
npm run bundle -- nameplate-white-card
```

打包产物为 `dist/nameplate-white-card.zip`，`index.html` 位于 ZIP 根目录。不要直接压缩上级 `text` 文件夹。

## 修改参数

正式模板按不可变版本管理，优先使用素材库的 `instance` 命令生成用户实例。运行中的实例支持 `await MG.updateProps(patch)`、`MG.resetProps()`；参数 schema、调用约定及导出流程见 [素材库说明](../../README.md)。

在复制出的实例 `props.html` 的 `window.MG_PROPS` 对象里填写覆盖值，未填写的值来自 `props.schema.json` 的 defaults。Agent 与后续 WebSDK 可以读取同一 schema；当前服务未确认支持独立 props 入参，修改后仍需重打实例 ZIP。

```js
window.MG_PROPS = {
  nameText: "陈思远",
  titleText: "导演 · 纪录片创作者",
  accentColor: "#2563eb"
};
```

| props | 含义 | 默认值 |
| --- | --- | --- |
| `nameText` | 姓名 | `Dr. Maya Chen` |
| `titleText` | 职务 / 副标题 | `Host · Neuroscientist` |
| `accentColor` | 强调色 | `#ff5a36` |
| `textColor` | 姓名颜色 | `#0f1115` |
| `titleColor` | 副标题 / 标签颜色 | `#5a6170` |
| `fontFamily` | 姓名字体 | `Montserrat Variable` |
| `titleFontFamily` | 副标题 / 标签字体 | `Montserrat Variable` |
| `fontSize` | 姓名字号（px） | `52` |
| `titleFontSize` | 副标题 / 标签字号（px） | `27` |
| `xPosition` | 距画布左侧（px） | `120` |
| `bottomOffset` | 距画布底部（px） | `110` |
| `maxWidth` | 铭牌最大宽度（缩放前 px） | `1000` |
| `scale` | 整体缩放 | `1` |
| `bgColor` | 卡片背景颜色 | `#ffffff` |

值的范围和可选字体见 `props.schema.json`。`0`、空字符串会保留；未知字段会报错。不接受任意 CSS `style`。参数不足时复制整个目录修改 HTML/CSS/GSAP；保持 `data-composition-id` 与 `window.__timelines` 的 key 一致。

`xPosition` / `bottomOffset` / `maxWidth` 使用 1920×1080 设计坐标；`scale` 以铭牌左下角缩放。长文本会换行，最终位置和尺寸组合仍需预览确认。`fontFamily` 仅接受项目内已打包字体，中文通过 Noto Sans SC 回退。

只修改字号/颜色/文字无需重新编译 JS；ZIP 的内容发生变化时仍需重打包、重新渲染。
