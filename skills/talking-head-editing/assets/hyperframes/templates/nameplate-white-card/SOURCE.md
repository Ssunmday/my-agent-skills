# 来源与改动

本地项目 `nameplate-white-card`（白底卡片铭牌）改用按样式命名的 ID；上游 block 仍为 `lt-clean-bar`，下方来源链接和原始文件哈希保持不变。

- 上游：[HeyGen Hyperframes / lt-clean-bar](https://github.com/heygen-com/hyperframes/blob/7862e271d16baa9052c78d3b85535ebc725cd136/registry/blocks/lt-clean-bar/lt-clean-bar.html)
- Commit：`7862e271d16baa9052c78d3b85535ebc725cd136`
- 原始源码 SHA-256：`6648b428ea74128368545a5cdf8d83a82e75dc468e9d3bbbac933e1463df5a67`
- 获取日期：2026-11-05
- 模板源码：Apache-2.0，保留 `licenses/Hyperframes-Apache-2.0.txt`。
- 修改：加入本地字体和 GSAP、props schema、文本/颜色/位置绑定、长文本换行、字体就绪等待、首帧隐藏；遮罩模板的扫描距离改为文字实测宽度。原始布局和主要进出场动画来自上述源码。
- GSAP 使用独立的 Standard License；字体使用 OFL-1.1，见 `licenses/`。项目不是仅由 Apache-2.0 组件组成。

## 本地资源版本

- `@fontsource-variable/montserrat@5.3.0` (OFL-1.1)
- `@fontsource-variable/noto-sans-sc@5.3.1` (OFL-1.1)
- `gsap@3.14.2`
