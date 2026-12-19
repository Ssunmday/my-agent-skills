# 果冻弹跳 · 广告文字

本模板为独立实现的果冻弹跳文字素材，不是剪映导出的工程或官方模板。未复制公开页面的成片、人物、图片、音乐或原始工程。采用“弹跳/弹性入场 + 果冻挤压回弹”的文字动画方向；没有可核对原模板视频，不宣称一比一复刻。

## 保留内容
原有文案、颜色、布局与时间轴保持：奶油黄主标题、白色次标题、珊瑚橙点缀、深梅色描边；约0.1–1.3秒逐字弹入，约3秒主标题二次轻弹，5.33秒开始退出。1080×1920、30fps、6秒、透明、无音频、品牌或水印。

## 工作归档依赖
根入口使用本地assets/gsap.min.js（GSAP 3.14.2）与assets/NotoSansCJK-Black.ttc，保留原字节。GSAP原版权声明位于脚本头部，许可说明：https://gsap.com/standard-license/ 。字体SIL Open Font License与版权保留于licenses/Noto-LICENSE.txt，上游来源：https://github.com/notofonts/noto-cjk 。根runtime.js与props.html为工程专用参数与动画实现。

## 发布入口
library/index.html内联同版专用CSS、DOM和动画工厂，使用固定共享GSAP 3.14.2与MG runtime 1.0.0；共享脚本只从公开HTTPS静态资源地址加载。发布入口沿用根props.html与props.schema.json，字体按library/release.json声明原始TTC路径，并用__HYPERFRAMES_ASSET_BASE__assets/NotoSansCJK-Black.ttc字面量交由宿主替换为发布CDN地址，不把临时工程下载入口用作运行时依赖。

发布服务必须保留本文件与字体授权。所有源网址及许可网址仅为文档引用，不用作私有或保留地址的自动下载替代。
