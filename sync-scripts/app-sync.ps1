param(
    [ValidateSet('publish', 'update')]
    [string]$Action = 'publish'
)

$ErrorActionPreference = 'Stop'
try {
    [Console]::InputEncoding  = [System.Text.UTF8Encoding]::new($false)
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding           = [System.Text.UTF8Encoding]::new($false)
} catch {}

$RootDir     = Split-Path -Parent $PSScriptRoot
$AppName     = 'BiliDownloader'
$LaunchRel   = 'start.bat'
$ProcessName = ''
$StopArgs    = ''
$ShutdownUrl = 'http://127.0.0.1:8765/api/shutdown'
$Branch      = 'main'

Set-Location $RootDir

function Find-GitExe {
    $candidates = @(
        'D:\Git\cmd\git.exe',
        'C:\Program Files\Git\cmd\git.exe',
        'C:\Program Files (x86)\Git\cmd\git.exe'
    )
    foreach ($p in $candidates) {
        if (Test-Path $p) { return $p }
    }
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    return $null
}

$GitExe = Find-GitExe
if (-not $GitExe) {
    Write-Host '[错误] 未检测到 Git，请先安装 Git for Windows 后重试。' -ForegroundColor Red
    Read-Host '按回车键关闭窗口' | Out-Null
    exit 1
}

function Invoke-GitCapture([string[]]$GitArgs) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $GitExe
    $psi.WorkingDirectory = $RootDir
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.StandardOutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $psi.StandardErrorEncoding = [System.Text.UTF8Encoding]::new($false)
    $escaped = $GitArgs | ForEach-Object {
        if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
    }
    $psi.Arguments = ($escaped -join ' ')
    $p = [System.Diagnostics.Process]::Start($psi)
    $stdout = $p.StandardOutput.ReadToEnd()
    $stderr = $p.StandardError.ReadToEnd()
    $p.WaitForExit()
    return [PSCustomObject]@{
        ExitCode = $p.ExitCode
        Stdout   = $stdout.Trim()
        Stderr   = $stderr.Trim()
    }
}

function Invoke-GitLive([string[]]$GitArgs) {
    & $GitExe @GitArgs
    return ($LASTEXITCODE -eq 0)
}

function Stop-TargetApp {
    $launchFull = Join-Path $RootDir $LaunchRel
    if ($StopArgs -and (Test-Path $launchFull) -and ($launchFull -match '\.exe$')) {
        try {
            Start-Process -FilePath $launchFull -ArgumentList $StopArgs -Wait -NoNewWindow -ErrorAction SilentlyContinue
        } catch {}
    }
    if ($ShutdownUrl) {
        try {
            Invoke-WebRequest -Uri $ShutdownUrl -Method POST -TimeoutSec 2 -UseBasicParsing | Out-Null
        } catch {}
    }
    if ($ProcessName) {
        $baseProc = $ProcessName -replace '\.exe$', ''
        Start-Sleep -Milliseconds 500
        $running = Get-Process -Name $baseProc -ErrorAction SilentlyContinue
        if ($running) {
            $running | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 400
        }
    }
}

function Start-TargetApp {
    if (-not $LaunchRel) { return }
    $launchFull = Join-Path $RootDir $LaunchRel
    if (-not (Test-Path $launchFull)) {
        Write-Host "[提示] 未找到启动目标: $LaunchRel" -ForegroundColor Yellow
        return
    }
    $ext = [System.IO.Path]::GetExtension($launchFull).ToLowerInvariant()
    if ($ext -eq '.py') {
        $pyw = Get-Command pythonw -ErrorAction SilentlyContinue
        if ($pyw) {
            Start-Process -FilePath $pyw.Source -ArgumentList "`"$launchFull`"" -WorkingDirectory $RootDir
        } else {
            Start-Process -FilePath 'python' -ArgumentList "`"$launchFull`"" -WorkingDirectory $RootDir
        }
    } elseif ($ext -eq '.vbs') {
        Start-Process -FilePath 'wscript.exe' -ArgumentList "`"$launchFull`"" -WorkingDirectory $RootDir
    } else {
        Start-Process -FilePath $launchFull -WorkingDirectory $RootDir
    }
}

function Invoke-Publish {
    Write-Host '========================================'
    Write-Host "   $AppName 程序发布更新（推送到 GitHub）"
    Write-Host '========================================'
    Write-Host ''

    if (-not (Test-Path (Join-Path $RootDir '.git'))) {
        Write-Host '[错误] 当前目录尚未初始化 Git 仓库。' -ForegroundColor Red
        Read-Host '按回车键关闭窗口' | Out-Null
        exit 1
    }

    $remoteRes = Invoke-GitCapture @('remote', 'get-url', 'origin')
    if ($remoteRes.ExitCode -ne 0 -or -not $remoteRes.Stdout) {
        Write-Host '尚未绑定【程序仓库】的 GitHub 地址（建议与个人数据仓库分开）。'
        Write-Host '示例：https://github.com/你的用户名/my-app.git'
        Write-Host ''
        $url = (Read-Host '请粘贴程序仓库 HTTPS 地址后回车').Trim()
        if (-not $url) {
            Write-Host ''
            Write-Host '已取消。'
            Read-Host '按回车键关闭窗口' | Out-Null
            exit 0
        }
        $addRes = Invoke-GitCapture @('remote', 'add', 'origin', $url)
        if ($addRes.ExitCode -ne 0) {
            Write-Host "[错误] 绑定远程仓库失败：$($addRes.Stderr)" -ForegroundColor Red
            Read-Host '按回车键关闭窗口' | Out-Null
            exit 1
        }
        Write-Host "已绑定程序仓库：$url" -ForegroundColor Green
        Write-Host ''
    } else {
        Write-Host "当前程序仓库：$($remoteRes.Stdout)"
        Write-Host ''
    }

    $statusRes = Invoke-GitCapture @('status', '--porcelain')
    if ($statusRes.ExitCode -eq 0 -and $statusRes.Stdout) {
        Write-Host '检测到以下程序文件变更：'
        Invoke-GitLive @('status', '-s') | Out-Null
        Write-Host ''
        $note = (Read-Host '请输入本次更新说明（直接回车使用默认时间）').Trim()
        if (-not $note) {
            $note = "update: $(Get-Date -Format 'yyyy-MM-dd HH:mm')"
        }
        if (-not (Invoke-GitLive @('add', '-A'))) {
            Write-Host '[错误] 暂存文件失败。' -ForegroundColor Red
            Read-Host '按回车键关闭窗口' | Out-Null
            exit 1
        }
        if (-not (Invoke-GitLive @('commit', '-m', $note))) {
            Write-Host '[错误] 提交变更失败。' -ForegroundColor Red
            Read-Host '按回车键关闭窗口' | Out-Null
            exit 1
        }
    } else {
        Write-Host '本地程序没有新的未提交改动，将直接推送到 GitHub...'
    }

    Write-Host ''
    Write-Host '正在推送到 GitHub...'
    Invoke-GitCapture @('branch', '-M', $Branch) | Out-Null
    if (-not (Invoke-GitLive @('push', '-u', 'origin', $Branch))) {
        Write-Host ''
        Write-Host '[提示] 推送失败，请检查网络连接或 GitHub 登录授权。' -ForegroundColor Yellow
        Read-Host '按回车键关闭窗口' | Out-Null
        exit 1
    }

    Write-Host ''
    Write-Host "[完成] 最新版 $AppName 已发布到 GitHub！" -ForegroundColor Green
    Write-Host '在其他电脑上双击「更新程序.bat」即可自动同步升级。'
    Write-Host ''
    Read-Host '按回车键关闭窗口' | Out-Null
}

function Invoke-Update {
    Write-Host '========================================'
    Write-Host "     $AppName 自动同步升级程序"
    Write-Host '========================================'
    Write-Host ''

    if (-not (Test-Path (Join-Path $RootDir '.git'))) {
        Write-Host '[错误] 当前目录不是通过 Git 管理的程序目录。' -ForegroundColor Red
        Read-Host '按回车键关闭窗口' | Out-Null
        exit 1
    }

    Write-Host "[1/3] 正在安全关闭运行中的 $AppName（不会影响个人数据与本地配置）..."
    Stop-TargetApp

    Write-Host '[2/3] 正在从 GitHub 拉取最新版程序...'
    $pulled = Invoke-GitLive @('pull', '--ff-only', 'origin', $Branch)
    if (-not $pulled) {
        Write-Host ''
        Write-Host '快速合并未命中，尝试 rebase 拉取...' -ForegroundColor Yellow
        $pulled = Invoke-GitLive @('pull', '--rebase', 'origin', $Branch)
    }
    if (-not $pulled) {
        Write-Host ''
        Write-Host '[错误] 拉取更新失败，请检查网络或本地是否有手动修改冲突。' -ForegroundColor Red
        Read-Host '按回车键关闭窗口' | Out-Null
        exit 1
    }

    Write-Host ''
    Write-Host "[3/3] 更新完成，正在重新启动 $AppName..."
    Start-TargetApp

    Write-Host ''
    Write-Host '[完成] 已成功升级到最新版本！' -ForegroundColor Green
    Start-Sleep -Milliseconds 1500
}

try {
    if ($Action -eq 'update') {
        Invoke-Update
    } else {
        Invoke-Publish
    }
} catch {
    Write-Host ''
    Write-Host "[错误] $($_.Exception.Message)" -ForegroundColor Red
    Read-Host '按回车键关闭窗口' | Out-Null
    exit 1
}
