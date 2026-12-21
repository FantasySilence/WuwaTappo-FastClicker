param(
    [switch]$SkipChecks,
    [switch]$Installer
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    throw "未找到虚拟环境：$python。请先创建 .venv 并安装依赖。"
}

Push-Location $root
try {
    if (-not $SkipChecks) {
        & $python -m pytest
        if ($LASTEXITCODE -ne 0) { throw "pytest 失败" }

        & $python -m ruff check .
        if ($LASTEXITCODE -ne 0) { throw "ruff 检查失败" }

        & $python -m mypy src
        if ($LASTEXITCODE -ne 0) { throw "mypy 检查失败" }
    }

    # 目录式发布，便于排查问题；不要改成 onefile。
    & $python -m PyInstaller packaging\wuwa-tappo-supplement.spec --noconfirm
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller 打包失败" }

    if ($Installer) {
        $iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
        if (-not $iscc) {
            throw "未找到 Inno Setup 的 ISCC.exe，无法生成安装向导。"
        }
        & $iscc.Source packaging\installer.iss
        if ($LASTEXITCODE -ne 0) { throw "Inno Setup 打包失败" }
    }
}
finally {
    Pop-Location
}
