$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$VenvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    $SysPython = Get-Command python -ErrorAction SilentlyContinue
    if (-not $SysPython) {
        Write-Host ""
        Write-Host "HATA: Bilgisayarda Python bulunamadi!" -ForegroundColor Red
        Write-Host "Lutfen https://www.python.org/downloads/ adresinden Python 3.10+ yukleyin"
        Write-Host "ve kurulum ekraninda 'Add Python to PATH' kutucugunu isaretleyin."
        Read-Host "Cikmak icin Enter'a basin"
        exit 1
    }

    & python -c "import sys; assert sys.version_info >= (3, 10)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Write-Host ""
        Write-Host "HATA: Gecerli bir Python 3.10+ surumu calistirilamadi (Windows Store kisayolu veya eski surum olabilir)." -ForegroundColor Red
        Write-Host "Lutfen python.org uzerinden Python 3.10+ kurup 'Add Python to PATH' secenegini isaretleyin."
        Read-Host "Cikmak icin Enter'a basin"
        exit 1
    }

    Write-Host "Sanal ortam bulunamadi. Olusturuluyor ve paketler yukleniyor..."
    python -m venv .venv
    & $VenvPython -m pip install --upgrade pip
    & $VenvPython -m pip install -r requirements.txt
}

$Port = if ($env:APP_PORT) { $env:APP_PORT } else { "8000" }
$Url = "http://127.0.0.1:$Port"
Write-Host "FilterMyJob baslatiliyor: $Url"
Start-Process $Url
& $VenvPython -m uvicorn app.main:app --host 127.0.0.1 --port $Port
