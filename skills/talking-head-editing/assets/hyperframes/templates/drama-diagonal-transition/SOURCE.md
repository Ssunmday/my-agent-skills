# 源码与资源

本工程依据文字需求原创制作，无用户素材或可访问视觉参考；借鉴常见移动剪辑软件的快速遮挡切镜语法，不声称逐帧复刻具体预设。

- index.html：真实矢量幕片与光带，没有背景底图、文字或音乐
- props.html / props.schema.json：默认参数与约束
- runtime.js：本项目原创同步、可寻址时间轴和参数更新 API
- assets/gsap.min.js：GSAP 3.14.2，源自 npm 包 gsap@3.14.2，保留分发文件授权头
- https://gsap.com/standard-license ：GSAP 标准免付费授权条款

运行入口不依赖工作台元数据、预览文件或 node_modules；用于浏览器 HTTP 加载或 HyperFrames 渲染。全部工程运行资源使用本地相对路径。
