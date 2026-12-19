# 来源

沿用 MediaKit `key-point`（重点贴纸）的字体、SVG 视觉和 GSAP 动画。当前版本将参数入口迁移到 `props.html`。在解压目录修改对应属性后可直接重新打包。

- 原模板版权与许可见 `licenses/`；字体使用 OFL-1.1，GSAP 使用其 Standard License。

## 外部资源

- 共享 GSAP / 字体: https://lf3-rtc-demo.volccdn.com/obj/rtc-aigc-assets/hyperframes/shared/
- 专属字体: https://lf3-rtc-demo.volccdn.com/obj/rtc-aigc-assets/hyperframes/bundles/text/key-point/1.0.0/assets/zcool-kuaile.ttf

- 本包的 MG runtime 根据模板内的参数规则校验并建立时间线。`props.schema.json` 供预览界面和 Agent 查阅，可从渲染包省略。
