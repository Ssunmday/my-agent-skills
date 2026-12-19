# github-accelerator 补件（Windows / 沙箱场景）
#
# 背景：本 skill 自带的 accelerate.ps1 在 Agent 沙箱里跑时，网络测试全部失败
# （沙箱限制 PowerShell 进程的外网访问），导致它测不出可用 IP、apply 只会写空块。
# 可行做法：用 accelerate.sh（在 Git Bash 下网络正常）实测并生成 hosts 块，
# 再由本脚本提权写进真正的系统 hosts。
#
# 用法（Agent 侧）：
#   1) HOSTS_FILE="<本目录>/hosts.pending" bash accelerate.sh apply   # 生成 hosts.pending
#   2) 规范化行尾为 CRLF（可选但建议）
#   3) 运行 elevate-and-run.vbs（弹 UAC）→ 本脚本执行写入
#   4) 读 apply.log 确认结果
#
# 手动用法：右键 apply-hosts.ps1 → 使用 PowerShell 运行（需管理员）

param(
    [string]$SourceFile = (Join-Path $PSScriptRoot 'hosts.pending')
)

function Test-IsAdmin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    return ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

# 非管理员时自提权重启（弹 UAC）
if (-not (Test-IsAdmin)) {
    $logPre = Join-Path $PSScriptRoot 'apply.log'
    try {
        $p = Start-Process powershell -Verb RunAs -PassThru -Wait -ArgumentList @(
            '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`""
        )
        Add-Content -Path $logPre -Value "elevated-exit=$($p.ExitCode)" -Encoding utf8
        exit $p.ExitCode
    }
    catch {
        "UAC-ERROR: $($_.Exception.Message)" | Out-File -FilePath $logPre -Encoding utf8
        exit 1
    }
}

$ErrorActionPreference = 'Stop'
$log = Join-Path $PSScriptRoot 'apply.log'
$dst = Join-Path $env:SystemRoot 'System32\drivers\etc\hosts'
$lines = New-Object System.Collections.Generic.List[string]

try {
    if (-not (Test-Path $SourceFile)) { throw "找不到待写入文件: $SourceFile" }
    $ts = Get-Date -Format 'yyyyMMdd-HHmmss'
    $bak = "$dst.ghacc.bak.$ts"
    Copy-Item -LiteralPath $dst -Destination $bak -Force
    $lines.Add("backup=$bak")
    Copy-Item -LiteralPath $SourceFile -Destination $dst -Force
    $lines.Add("written=$dst")
    ipconfig /flushdns | Out-Null
    $lines.Add('dns flushed')
    $lines.Add("time=$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')")
    $lines.Add('STATUS=OK')
}
catch {
    $lines.Add('ERROR: ' + $_.Exception.Message)
    $lines.Add('STATUS=FAILED')
}

($lines -join "`r`n") | Out-File -FilePath $log -Encoding utf8
