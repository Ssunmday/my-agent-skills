# 来源与改动

`flash-moment`（闪光时刻）由 mediakit `byted-ad-marketing-edit/assets/templates/flash-moment` 改造而来，视觉与主要动效沿用原模板。

- 参考风格：剪映「发光模糊 / 流光扩散 / 星芒闪烁」类效果。
- 改造日期：2026-11-10
- 改造内容：
  - 输入从 `data-composition-variables` 迁移为 `props.schema.json` + `props.html`；
  - 运行时迁移为统一的 `window.MG` 契约（initialize / updateProps / resetProps / getProps / getTimeline / dispose）；
  - 模板前端不再依赖 CDN，字体与 GSAP 本地化；
  - 新增 `?preview=1` 独立预览模式（循环播放，不改变无参数渲染契约）。
- 原模板版权与许可见 `licenses/`；字体使用 OFL-1.1，GSAP 使用其 Standard License。
## 外部资源

- 共享 GSAP / 字体 / MG runtime: https://lf3-rtc-demo.volccdn.com/obj/rtc-aigc-assets/hyperframes/shared/

