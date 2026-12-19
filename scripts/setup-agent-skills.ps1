# 一键恢复：把中心库里的技能挂到本机各个 Agent 的目录上（只建文件夹链接，不改技能本体）
# 用法：右键“使用 PowerShell 运行”，或双击同级的“一键恢复.cmd”。可重复运行，已挂好的会跳过。
# 可选参数：-Force  连“还没安装的 Agent 目录”也提前建好链接
param([switch]$Force)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot          # ...\AgentSkills
$Hub      = Join-Path $RepoRoot 'skills'              # 中心库：...\AgentSkills\skills
$HomeDir  = $env:USERPROFILE

if (-not (Test-Path -LiteralPath $Hub)) { Write-Host "找不到中心库 skills 文件夹：$Hub" -ForegroundColor Red; exit 1 }

$script:created = 0; $script:ok = 0; $script:skipped = 0

function Ensure-Junction([string]$LinkPath, [string]$Target) {
    if (Test-Path -LiteralPath $LinkPath) {
        $item = Get-Item -LiteralPath $LinkPath -Force
        if ($item.LinkType -eq 'Junction' -or $item.LinkType -eq 'SymbolicLink') {
            $cur = @($item.Target)[0]
            if ($cur -and ($cur.TrimEnd('\') -ieq $Target.TrimEnd('\'))) { $script:ok++; return }
            Write-Host "  [跳过] $LinkPath 已链接到别处：$cur" -ForegroundColor Yellow; $script:skipped++; return
        }
        if ($item.PSIsContainer) {
            $hasChild = Get-ChildItem -LiteralPath $LinkPath -Force -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($hasChild) { Write-Host "  [跳过] $LinkPath 是真实文件夹且不为空，未动它（请先手动把内容移进中心库）" -ForegroundColor Yellow; $script:skipped++; return }
            Remove-Item -LiteralPath $LinkPath -Force
        } else {
            Write-Host "  [跳过] $LinkPath 是个文件，未动它" -ForegroundColor Yellow; $script:skipped++; return
        }
    }
    $parent = Split-Path -Parent $LinkPath
    if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    New-Item -ItemType Junction -Path $LinkPath -Target $Target | Out-Null
    Write-Host "  [新建] $LinkPath  ->  $Target" -ForegroundColor Green
    $script:created++
}

Write-Host "中心库：$Hub"

# 1) 跨 Agent 通用目录（Claude Code / Codex / Gemini CLI / Cursor / Copilot / Cline / OpenCode / Zed 等默认就读这里）
Write-Host "`n[1/4] 通用共享目录 ~/.agents/skills"
Ensure-Junction (Join-Path $HomeDir '.agents\skills') $Hub

# 2) 整个技能目录共享的 Agent：把这些 Agent 自己的 skills 目录整体指向中心库
#    仅当该 Agent 的数据文件夹已存在（= 这台电脑装过它）才建；想提前建好可加 -Force
Write-Host "`n[2/4] 整目录共享的 Agent"
$wholeDirAgents = [ordered]@{
    'Claude Code'     = "$HomeDir\.claude\skills"
    'Gemini CLI'      = "$HomeDir\.gemini\skills"
    'Cursor'          = "$HomeDir\.cursor\skills"
    'Windsurf'        = "$HomeDir\.codeium\windsurf\skills"
    'Cline'           = "$HomeDir\.cline\skills"
    'GitHub Copilot'  = "$HomeDir\.copilot\skills"
    'OpenCode'        = "$HomeDir\.config\opencode\skills"
}
foreach ($name in $wholeDirAgents.Keys) {
    $link = $wholeDirAgents[$name]
    $appDir = Split-Path -Parent $link
    if ((Test-Path -LiteralPath $appDir) -or $Force) { Write-Host " $name"; Ensure-Junction $link $Hub }
    else { Write-Host " [未安装，跳过] $name ($link)" -ForegroundColor DarkGray }
}

# 3) 按技能逐个挂载的 Agent：这些目录里还有它们自己的文件，只把中心库里的每个技能挂进去
Write-Host "`n[3/4] 按技能挂载的 Agent"
$perSkillAgents = [ordered]@{
    'WorkBuddy'            = "$HomeDir\.workbuddy\skills"
    'DeepSeek Harness'     = "$HomeDir\.dsh\skills"
    '豆包 (~/Doubao/skills)' = "$HomeDir\Doubao\skills"
}
# 说明：豆包“技能商店”目录（AppData 下 workspace\.skills）是豆包自己管理的内部目录，
# 脚本不往里批量添加技能；商店技能换电脑后登录豆包账号在「技能」里重装即可。
# 之前已经挂在那里的（如 talking-head-editing）会原样保留。
$skills = @(Get-ChildItem -LiteralPath $Hub -Directory | Select-Object -ExpandProperty Name)
foreach ($name in $perSkillAgents.Keys) {
    $agentDir = $perSkillAgents[$name]
    if (-not (Test-Path -LiteralPath $agentDir)) { Write-Host " [未安装，跳过] $name ($agentDir)" -ForegroundColor DarkGray; continue }
    Write-Host " $name"
    foreach ($s in $skills) { Ensure-Junction (Join-Path $agentDir $s) (Join-Path $Hub $s) }
}

# 4) 汇总
Write-Host "`n[4/4] 完成：新建 $($script:created) 个链接，已存在 $($script:ok) 个，跳过 $($script:skipped) 个"
Write-Host "中心库共 $($skills.Count) 个技能：$($skills -join '、')"