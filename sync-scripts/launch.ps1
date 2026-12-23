$ErrorActionPreference = 'Stop'
try {
    [Console]::InputEncoding  = [System.Text.UTF8Encoding]::new($false)
    [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $OutputEncoding           = [System.Text.UTF8Encoding]::new($false)
} catch {}

$RootDir = Split-Path -Parent $PSScriptRoot
Set-Location $RootDir

$VenvPy = Join-Path $RootDir '.venv\Scripts\python.exe'
$ReqFile = Join-Path $RootDir 'requirements.txt'
$HashFile = Join-Path $RootDir '.venv\.req_hash'

if (-not (Test-Path $VenvPy)) {
    Write-Host '[初始化] 首次在本机运行，正在创建 Python 虚拟环境并安装依赖...' -ForegroundColor Cyan
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        Write-Host '[错误] 未检测到 Python，请先安装 Python 3.10+ 后重试。' -ForegroundColor Red
        Read-Host '按回车键关闭窗口' | Out-Null
        exit 1
    }
    & python -m venv (Join-Path $RootDir '.venv')
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[错误] 创建虚拟环境失败。' -ForegroundColor Red
        Read-Host '按回车键关闭窗口' | Out-Null
        exit 1
    }
}

$curHash = (Get-FileHash -Path $ReqFile -Algorithm SHA256).Hash
$oldHash = if (Test-Path $HashFile) { (Get-Content -Path $HashFile -Raw).Trim() } else { '' }

if ($curHash -ne $oldHash) {
    Write-Host '[依赖同步] 检测到依赖更新，正在安装 requirements.txt...' -ForegroundColor Cyan
    & $VenvPy -m pip install -r $ReqFile
    if ($LASTEXITCODE -ne 0) {
        Write-Host '[错误] 安装依赖失败，请检查网络连接。' -ForegroundColor Red
        Read-Host '按回车键关闭窗口' | Out-Null
        exit 1
    }
    Set-Content -Path $HashFile -Value $curHash -Encoding Ascii
}

& $VenvPy (Join-Path $RootDir 'run.py')
if ($LASTEXITCODE -ne 0) {
    Read-Host '程序异常退出，按回车键关闭窗口' | Out-Null
}
