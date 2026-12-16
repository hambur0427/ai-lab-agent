param(
    [switch]$SkipFrontendBuild
)

$ErrorActionPreference = "Stop"
$projectRoot = $PSScriptRoot
$buildDir = "C:\Users\hank\.venvs\lab-rag-frontend-build"
$pythonExe = "C:\Users\hank\.venvs\lab-rag\Scripts\python.exe"

if (-not $SkipFrontendBuild) {
    Write-Host "[1/2] 編譯 Next.js 前端..." -ForegroundColor Cyan
    if (Test-Path "$buildDir\src") {
        Remove-Item -Recurse -Force "$buildDir\src"
    }
    Copy-Item -Recurse -Force "$projectRoot\frontend\src" -Destination "$buildDir\src"
    Push-Location $buildDir
    try {
        npm run build
        if ($LASTEXITCODE -ne 0) { throw "Next.js 編譯失敗" }
    } finally {
        Pop-Location
    }
    if (Test-Path "$projectRoot\frontend\out") {
        Remove-Item -Recurse -Force "$projectRoot\frontend\out"
    }
    Copy-Item -Recurse -Force "$buildDir\out" -Destination "$projectRoot\frontend\out"
}

Write-Host "[2/2] 啟動 Lab RAG 伺服器 (http://127.0.0.1:8000)..." -ForegroundColor Green
Set-Location $projectRoot
& $pythonExe server.py
