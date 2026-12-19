# 源码与复现

原创运动转场，工程 ID：sport-surge。未使用实拍、外部图片、声音或参考图。

- index.html：透明画布、几何层和参数声明
- props.html：默认值与宿主参数
- props.schema.json：可编辑参数及约束
- runtime.js：确定性暂停时间轴与 MG 参数热更新
- assets/gsap.min.js：固定版本动画依赖，完整保留版权声明
- package.json、package-lock.json：依赖版本和包管理校验

画布 1080 × 1920，30 fps，6 秒，共 180 帧。主色/强调色、强度、左右方向可改变；无随机时间与壁钟依赖。

时间轴源同参数可重建：GSAP timelines 注册于 window.__timelines['sport-surge']。参数验证成功后重建真实图层时间轴，并保留当前时间；未知字段、越界、非冻结时长更新会被拒绝。每个实际 sampled timestamp 完全由 seek 时间决定。

锁定依赖来源与字节 SHA-256 见 dependencies.json。GSAP 3.14.2 npm 分发使用其标准许可，许可证来源和当前许可文本见 licenses/GSAP.txt。

预览与工程从同版本源码生成。制作自检的项目结构、参数、seek、开尾透明状态与抽样画面分别记录，不代表其他剪辑器的全面兼容验收。
