# 收编新技能：把各 Agent 自己目录里“新下载的、还是真实文件夹”的技能搬进中心库，并在原位置换成链接。
# 用法：双击“收编新技能.cmd”，或 powershell -ExecutionPolicy Bypass -File scripts\collect-new-skills.ps1
# 可选：加 -DryRun 只预览不搬运。
# 说明：写入 ~/.agents/skills（以及已整目录链接的 Agent 目录）的技能本来就直接落在中心库里，不需要本脚本；
#       本脚本只处理“按技能逐个挂载”的 Agent（WorkBuddy / DeepSeek Harness / 豆包 ~/Doubao/skills）。
param([switch]$DryRun)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Hub      = Join-Path $RepoRoot 'skills'
$HomeDir  = $env:USERPROFILE
if (-not (Test-Path -LiteralPath $Hub)) { Write-Host "找不到中心库：$Hub" -ForegroundColor Red; exit 1 }

# 明确不收编的技能（保留原地）
$exclude = @('capsule-cinema')

$perSkillDirs = [ordered]@{
    'WorkBuddy'                = "$HomeDir\.workbuddy\skills"
    'DeepSeek Harness'         = "$HomeDir\.dsh\skills"
    '豆包 (~/Doubao/skills)'   = "$HomeDir\Doubao\skills"
}

$moved = 0; $skipped = 0
foreach ($agent in $perSkillDirs.Keys) {
    $dir = $perSkillDirs[$agent]
    if (-not (Test-Path -LiteralPath $dir)) { continue }
    $hubNames = @(Get-ChildItem -LiteralPath $Hub -Directory | Select-Object -ExpandProperty Name)
    foreach ($item in @(Get-ChildItem -LiteralPath $dir -Directory -Force)) {
        if ($item.LinkType) { continue }                       # 已经是链接：跳过
        if ($exclude -contains $item.Name) { continue }        # 排除名单
        if ($hubNames -contains $item.Name) {
            Write-Host "  [需手动处理] $agent 里有同名真实文件夹：$($item.FullName)（中心库里已有同名技能，未覆盖）" -ForegroundColor Yellow
            $skipped++; continue
        }
        if ($DryRun) { Write-Host "  [将收编] $agent : $($item.Name)"; $moved++; continue }
        Move-Item -LiteralPath $item.FullName -Destination (Join-Path $Hub $item.Name)
        New-Item -ItemType Junction -Path (Join-Path $dir $item.Name) -Target (Join-Path $Hub $item.Name) | Out-Null
        Write-Host "  [已收编] $agent : $($item.Name)" -ForegroundColor Green
        $moved++
    }
}

$count = @(Get-ChildItem -LiteralPath $Hub -Directory).Count
if ($DryRun) { Write-Host "`n预览完成：将收编 $moved 个，需手动处理 $skipped 个；中心库现有 $count 个技能" }
else {
    Write-Host "`n完成：新收编 $moved 个，需手动处理 $skipped 个；中心库现有 $count 个技能"
    if ($moved -gt 0) { Write-Host "记得把中心库推送到 GitHub（跟豆包说一句“把技能库推送到 GitHub”即可）。" }
}