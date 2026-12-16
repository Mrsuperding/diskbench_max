# FIO 平台 - 反向 SSH 隧道保活脚本
# 等效于 autossh，断线自动重连
# 用法：在 PowerShell 中运行 .\vpn_keepalive.ps1
# 或注册为计划任务自动启动

$RemoteHost = "10.83.51.108"
$RemoteUser = "root"
$RemotePass = "Block@1234"  # 如果用密钥认证，删除此行
$JumpHost = "100.85.246.158"
$JumpPort = 2222
$CheckInterval = 10  # 每 10 秒检查一次

Write-Host "=== FIO 平台反向 SSH 隧道保活 ===" -ForegroundColor Cyan
Write-Host "远程服务器: $RemoteHost" -ForegroundColor Gray
Write-Host "隧道目标: $JumpHost`:$JumpPort -> 远程 2222" -ForegroundColor Gray
Write-Host "检查间隔: ${CheckInterval}s" -ForegroundColor Gray
Write-Host ""

# 检查 ssh 是否可用
$sshPath = (Get-Command ssh.exe -ErrorAction SilentlyContinue).Source
if (-not $sshPath) {
    Write-Host "ERROR: ssh.exe not found in PATH" -ForegroundColor Red
    exit 1
}
Write-Host "SSH path: $sshPath" -ForegroundColor Gray

$retryCount = 0

while ($true) {
    # 检查隧道是否存活：尝试通过远程服务器的 2222 端口连东莞跳板机
    $testResult = & ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o BatchMode=yes `
        $RemoteUser@$RemoteHost `
        "echo TUNNEL_CHECK_OK" 2>$null

    if ($LASTEXITCODE -eq 0 -and $testResult -match "TUNNEL_CHECK_OK") {
        # 隧道存活，检查远程 2222 端口是否在监听
        $portCheck = & ssh -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o BatchMode=yes `
            $RemoteUser@$RemoteHost `
            "ss -tln | grep :2222" 2>$null

        if ($portCheck) {
            if ($retryCount -gt 0) {
                Write-Host "[$(Get-Date -Format 'HH:mm:ss')] 隧道已恢复 (重连 $retryCount 次后)" -ForegroundColor Green
                $retryCount = 0
            }
            Start-Sleep -Seconds $CheckInterval
            continue
        }
    }

    # 隧道不存活，重新建立
    $retryCount++
    $timestamp = Get-Date -Format 'HH:mm:ss'
    Write-Host "[$timestamp] 隧道断开，第 $retryCount 次重连..." -ForegroundColor Yellow

    # 杀掉旧的 ssh -R 进程
    Get-Process ssh -ErrorAction SilentlyContinue | Where-Object {
        $_.CommandLine -match "ssh -R" -or $_.CommandLine -match "2222:100.85"
    } | Stop-Process -Force -ErrorAction SilentlyContinue

    # 也通过 taskkill 清理
    & taskkill /F /IM ssh.exe /FI "WINDOWTITLE eq *tunnel*" 2>$null | Out-Null

    Start-Sleep -Seconds 2

    # 启动新的反向隧道
    # 使用 Start-Process 在后台启动，窗口标题标记为 tunnel
    $sshArgs = @(
        "-R", "${JumpPort}:${JumpHost}:22",
        "-o", "ServerAliveInterval=30",
        "-o", "ServerAliveCountMax=3",
        "-o", "StrictHostKeyChecking=no",
        "-o", "ExitOnForwardFailure=yes",
        "-o", "BatchMode=yes",
        "${RemoteUser}@${RemoteHost}",
        "-f"  # 后台运行
    )

    Write-Host "[$timestamp] 执行: ssh $($sshArgs -join ' ')" -ForegroundColor Gray

    & ssh @sshArgs 2>&1 | ForEach-Object {
        Write-Host "  $_" -ForegroundColor DarkGray
    }

    if ($LASTEXITCODE -eq 0) {
        Write-Host "[$timestamp] 隧道建立成功" -ForegroundColor Green
        $retryCount = 0
        Start-Sleep -Seconds $CheckInterval
    } else {
        Write-Host "[$timestamp] 隧道建立失败 (exit=$LASTEXITCODE)，${CheckInterval}s 后重试" -ForegroundColor Red
        Start-Sleep -Seconds $CheckInterval
    }
}
