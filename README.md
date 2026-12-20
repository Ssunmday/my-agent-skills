# AgentSkills · 我的 AI Agent 技能中心库

所有 Agent（豆包、WorkBuddy、DeepSeek Harness，以及以后装的 Claude Code / Codex / Gemini CLI 等）共用这一份技能。
改一处，全部生效；换电脑 clone 下来跑一下“一键恢复”就行。

## 目录结构

```
AgentSkills\
├─ skills\                      ← 中心库：所有技能的唯一实体（10 个）
│   ├─ talking-head-editing\    ← 口播视频精剪（豆包）
│   ├─ autoglm-browser-agent\   ← 浏览器自动化
│   ├─ openmotion\              ← 动效
│   ├─ douyin-video-notes\      ← WorkBuddy 系列 5 个
│   ├─ github-accelerator\
│   ├─ motion-showreel\
│   ├─ restricted-network-github-install\
│   ├─ srt-whiteboard-animation\
│   ├─ code-animation-prompts\  ← DeepSeek Harness 系列 2 个
│   └─ fy-code-animation\
├─ prompts\                     ← 给任意 Agent 直接执行的提示词（复制粘贴用）
│   ├─ 01-换新电脑-恢复技能库.txt
│   ├─ 02-新装Agent-接入技能库.txt
│   └─ 03-新下载技能后-收编并推送.txt
├─ scripts\
│   ├─ setup-agent-skills.ps1   ← 在各 Agent 目录里建文件夹链接（junction）
│   └─ collect-new-skills.ps1   ← 把各 Agent 目录里新下载的技能收编进中心库并换成链接
├─ 一键恢复.cmd                 ← 双击运行 setup-agent-skills.ps1
├─ 收编新技能.cmd               ← 双击运行 collect-new-skills.ps1
├─ .gitignore
└─ README.md
```

## 换新电脑怎么恢复（3 步）

1. 安装 Git（https://git-scm.com/download/win）。
2. 把本仓库 clone 到固定位置（Windows 下必须是这个路径，用户名按新电脑的来）：
   `C:\Users\<你的用户名>\AgentSkills`
3. 双击里面的 **一键恢复.cmd**，看到“新建/已存在”提示即可。之后每装一个新的 Agent（Claude Code、Gemini CLI 等），再双击一次就行。

脚本做的事（全部是 Windows 文件夹链接 junction，不改技能本体，可反复运行）：

- `~\.agents\skills` → `AgentSkills\skills`：通用共享目录，Claude Code / Codex / Gemini CLI / Cursor / Copilot / Cline / OpenCode 等默认就读这里，装上即用。
- Claude Code `~\.claude\skills`、Gemini CLI `~\.gemini\skills`、Cursor `~\.cursor\skills`、Windsurf `~\.codeium\windsurf\skills`、Cline `~\.cline\skills`、Copilot `~\.copilot\skills`、OpenCode `~\.config\opencode\skills`：检测到装了对应 Agent 就整目录指向中心库。
- WorkBuddy `~\.workbuddy\skills`、DeepSeek Harness `~\.dsh\skills`、豆包 `~\Doubao\skills`：目录里还有它们自己的文件，所以按“一个技能一个链接”挂进去。

## 日常怎么用

- **在哪下载新技能会直接进中心库？**
  - 写 `~\.agents\skills` 的（`npx skills add`、Claude Code / Codex / Gemini CLI / Cursor / Copilot 等）以及装了整目录链接的 Agent 目录（`~\.claude\skills` 等）→ 直接落在中心库，**自动生效**。
  - WorkBuddy、DeepSeek Harness、豆包 `~\Doubao\skills` 里新下载的技能是各 Agent 自己目录下的真实文件夹 → **不会自动进库**，需要收编：双击 **收编新技能.cmd**（或在任意 Agent 里粘贴 `prompts\03-新下载技能后-收编并推送.txt`）。脚本会把它搬进中心库、在原位置换成链接；同名冲突会提示不覆盖。
  - 豆包技能商店里装的技能存在 AppData 内部目录，不进中心库，跟账号走。
- **加技能**：把技能文件夹放进 `skills\` 后，双击一次“一键恢复.cmd”（或让我挂），所有 Agent 都能用。
- **改技能**：直接改 `skills\` 里的文件，改完全部 Agent 生效。
- **删技能**：删 `skills\` 里的文件夹，再把各 Agent 目录里残留的链接删掉即可（或让我清理）。
- **豆包技能商店里装的技能**（如 talking-head-editing）是跟账号走的，换电脑后在豆包「技能」里重装即可；本仓库里也有一份备份。
- **推送到 GitHub**：跟豆包说一句“把技能库推送到 GitHub”，或在本文件夹执行 `git add -A && git commit -m "更新" && git push origin main`。

## 同步到 Git

已推送到：https://github.com/Ssunmday/my-agent-skills.git （main 分支，远程 origin 已配置好）。换电脑直接 clone 即可。

## 注意事项

- `.venv\`、`node_modules\`、`*.mp4` 等大文件/依赖已写进 `.gitignore`，不进仓库；换电脑后技能首次运行如需依赖会按技能自带说明重装（如 `motion-showreel` 需要 npm install、`srt-whiteboard-animation` 需要建 Python 虚拟环境）。
- `C:\Users\ZhuanZ1\Doubao\skills\capsule-cinema`（1.26 GB）不在本方案内，原地未动。
- 迁移前的原始备份在 `C:\Users\ZhuanZ1\AgentSkills_backup_20261219`，确认无问题后可以自行删除。