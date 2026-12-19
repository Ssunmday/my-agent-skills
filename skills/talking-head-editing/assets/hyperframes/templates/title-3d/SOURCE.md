# 来源与改动

`title-3d`（3D 立体标题）是按剪映 / CapCut 中「3D 透视文字」「立体挤出标题」「逐层翻入」类效果重新实现的原创 HyperFrames 工程，不是对任何付费模板文件的复制。

- 参考风格：CapCut 的 3D Perspective Text、Cinematic Title、Staggered Title Reveal 等热门文字模板。
- 实现方式：透明文字层叠加逐像素 `text-shadow` 形成挤出厚度，配合 3D `rotateX / rotateY` 入场，使用 GSAP timeline 驱动。
- 实现日期：2026-11-10
- 本工程代码：按 MediaKit HyperFrames 文本模板范式编写（props schema + MG runtime + GSAP timeline）。
- 未使用上游模板源码，因此不附带 Hyperframes Apache-2.0 源码声明；`licenses/` 中保留字体与 GSAP 许可供分发时使用。

## 本地资源版本

- `@fontsource-variable/montserrat@5.3.0` (OFL-1.1)
- `@fontsource-variable/noto-sans-sc@5.3.1` (OFL-1.1)
- `gsap@3.14.2`
## 外部资源

- 共享 GSAP / 字体 / MG runtime: https://lf3-rtc-demo.volccdn.com/obj/rtc-aigc-assets/hyperframes/shared/

