# 外部同步配置（飞书 / Notion）

两个出口默认**关闭**。未配置时统一返回「未配置」，不影响本地 Excel 与文件产出。

原则：**没有真实写入并读回验证的出口，不得报告「已打通」。** 代码流程一律是「查询 → 存在则更新，否则新增 → 读回校验」，读回失败返回「已写入未读回」，不算成功。

## 凭证管理

凭证只从两处读取，且绝不写入技能正文、报告或日志：

1. 本地配置文件 `D:\VideoNotes\config\config.json`
2. 环境变量（优先级更高）

```bash
export DV_FEISHU_APP_ID=...
export DV_FEISHU_APP_SECRET=...
export DV_FEISHU_APP_TOKEN=...
export DV_FEISHU_TABLE_ID=...
export DV_NOTION_TOKEN=...
export DV_NOTION_DATABASE_ID=...
```

## 飞书多维表格

### 1. 建企业与自建应用

在飞书开放平台创建**企业自建应用**，记录 `App ID` 与 `App Secret`。

### 2. 开通权限

应用需具备多维表格读写权限，通常是 `bitable:app`（查看、评论、编辑和管理多维表格）。

### 3. 把应用加为文档协作者

打开目标多维表格 → 右上角「...」→「更多」→「添加文档应用」，把该应用加入并给予**可编辑**权限。**这一步最常被漏掉，漏掉会报权限错误。**

### 4. 取 app_token 与 table_id

多维表格 URL 形如：

```
https://xxx.feishu.cn/base/<app_token>?table=<table_id>&view=<view_id>
```

`base/` 后面那串是 `app_token`，`table=` 后面是 `table_id`。

### 5. 建字段

表中需存在与下列字段同名的列（类型建议全部用「文本」，长文本字段支持换行）：

处理时间、视频ID、作者、标题、来源链接、时长、文字来源、摘要、核心观点、处理状态、错误原因、完整文案路径、报告路径

字段名不一致会导致写入报错或读回校验失败。

### 6. 配置

```json
{
  "sync": {
    "feishu": {
      "enabled": true,
      "base_url": "https://open.feishu.cn/open-apis",
      "app_id": "cli_xxx",
      "app_secret": "xxx",
      "app_token": "xxx",
      "table_id": "tblxxx"
    }
  }
}
```

### 7. 验证

```bash
"$PY" "$SKILL/dv.py" sync <task_id> --target feishu
```

期望返回 `已同步（已读回验证）`。若返回「已写入未读回」，检查字段名与列类型。

## Notion

### 1. 建集成

在 Notion 创建 **internal integration**，拿到 `Secret`（形如 `ntn_xxx` 或 `secret_xxx`）。

### 2. 把页面授权给集成

打开目标数据库所在页面 →「...」→「Connections」→ 添加该集成。**不授权会报 `object_not_found`。**

### 3. 取 database_id

数据库 URL 形如：

```
https://www.notion.so/<workspace>/<database_id>?v=<view_id>
```

32 位十六进制串就是 `database_id`。若数据库是以 page 形式打开，可通过 Notion API 的 search 接口查 id。

### 4. 建属性

需存在同名属性：

| 属性名 | 类型 |
| --- | --- |
| 标题 | Title |
| 视频ID | Text |
| 作者 | Text |
| 来源链接 | URL |
| 摘要 | Text |
| 核心观点 | Text |
| 处理状态 | Text |
| 报告路径 | Text |

注意 Notion 单个 rich_text 片段上限约 2000 字符，代码已按 1900 截断。

### 5. 配置

```json
{
  "sync": {
    "notion": {
      "enabled": true,
      "base_url": "https://api.notion.com/v1",
      "api_version": "2022-06-28",
      "token": "ntn_xxx",
      "database_id": "xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
    }
  }
}
```

### 6. 验证

```bash
"$PY" "$SKILL/dv.py" sync <task_id> --target notion
```

## 同步的性质

- **幂等**：按「视频ID」查询，命中则更新，否则新增，不会产生重复记录。
- **可单独重试**：同步失败保留本地结果，重跑 `sync` 只走网络出口，不重新下载、不重新转写。
- **本地优先**：同步是附加动作，任何同步失败都不影响 Excel 与文件产物。
