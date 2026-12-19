# 来源与改动

`split-reveal`（揭晓转场）由 mediakit `byted-ad-marketing-edit/assets/templates/split-reveal` 改造而来，视觉与主要动效沿用原模板。

- 参考风格：前后对比、改造揭晓、A/B 切换类转场。
- 改造日期：2026-11-10
- 改造内容：
  - 输入从 `data-composition-variables` 迁移为 `props.schema.json` + `props.html`；
  - 运行时迁移为统一的 `window.MG` 契约（initialize / updateProps / resetProps / getProps / getTimeline / dispose）；
  - 模板沿用共享字体、GSAP 与 MG runtime；
  - 新增 `?preview=1` 独立预览模式（循环播放，不改变无参数渲染契约）。
- 原模板版权与许可见 `licenses/`；字体使用 OFL-1.1，GSAP 使用其 Standard License。
## 外部资源

- 共享 GSAP / 字体 / MG runtime: https://lf3-rtc-demo.volccdn.com/obj/rtc-aigc-assets/hyperframes/shared/
- A、B 示例视频引用共享目录 hyperframes/shared/assets/。正式使用时通过 props 指定实际视频。
