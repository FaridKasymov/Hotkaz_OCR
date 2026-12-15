param([string]$InstallDir, [switch]$NoUi, [switch]$NoRestart, [switch]$CheckOnly,
      [string]$MetadataFile, [string]$SignatureFile, [string]$PackageFile)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$publicKey = '<RSAKeyValue><Modulus>ypquBNrVopn1nBT2JtCqWyL7Uyn8ccDt+fNxiPOve1JuFL3C/efixmlD0mb4B/raUyWazdCdgidHWPcm7MDcwUxY6kcnz4Xj3OkigvTz2JxQXs2vEFl1PCUB6v1F8dXShfX+oIDXApCMnG/DsesumzFBjLcR6kR4u62YPkqJ7tSXqX2YGwamy+/ql8/TpSQjm19alnFnNB91dLbhbtRAxLMICYmppIslFpu7d2+dMTHAjp2V5uc28dP4F3fQznL+p7nh+GFae3IV1nu61qlbkQQs4LpFnKAfuhrOQVAwuYNLBV1LEpEYOYzorUSLAzcea6461UA9JPZ2fhWhHvUTQSSOyDkUUKiOfeIY46clxgg45Yf0tK6p5Sb4gHVL9KASYtOI5tD2M5iugzVTRkKnWz53Lvz/FEkLEIJ8hlaVidocf8Zfs144gM1ryGmIoV3jZXVgyQ2k27qiAnRLEyPau1Wygn2g4d9UDWp94CAf4rjx6iz3XwtXmDkB6Tq5hzCh</Modulus><Exponent>AQAB</Exponent></RSAKeyValue>'
$repository = 'FaridKasymov/Hotkaz_OCR'
$cache = $null
$mutex = [Threading.Mutex]::new($false, 'Local\HotelOCROnlineUpdate')
$owned = $false
function Read-Version([string]$path, [switch]$Json) {
    if (-not (Test-Path -LiteralPath $path)) { return [version]'0.0.0' }
    if ($Json) { return [version]((Get-Content -Raw -Encoding UTF8 $path | ConvertFrom-Json).version) }
    $text = Get-Content -Raw -Encoding UTF8 $path
    if ($text -match '^\s*(\d+\.\d+\.\d+(?:\.\d+)?)') { return [version]$matches[1] }
    return [version]'0.0.0'
}
try {
    try { $owned = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $owned = $true }
    if (-not $owned) { throw 'Проверка обновлений уже выполняется.' }
    if (-not $InstallDir) { $InstallDir = $PSScriptRoot }
    $InstallDir = [IO.Path]::GetFullPath($InstallDir)
    if (-not (Test-Path -LiteralPath (Join-Path $InstallDir 'LocalPassportOCR.exe'))) { throw 'Запустите проверку из папки установленного OCR.' }
    $cache = Join-Path ([IO.Path]::GetTempPath()) ('hotel-ocr-update-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $cache | Out-Null
    $headers = @{ 'User-Agent'='HotelLocalOCR-Updater'; 'Accept'='application/vnd.github+json' }
    if (-not $MetadataFile) {
        $release = Invoke-RestMethod -Uri "https://api.github.com/repos/$repository/releases/latest" -Headers $headers -TimeoutSec 30
        $meta = @($release.assets | Where-Object name -eq 'update.json')
        $sig = @($release.assets | Where-Object name -eq 'update.json.sig')
        if ($meta.Count -ne 1 -or $sig.Count -ne 1) { throw 'Релиз не содержит подписанного списка обновлений.' }
        $MetadataFile=Join-Path $cache 'update.json'; $SignatureFile=Join-Path $cache 'update.json.sig'
        Invoke-WebRequest -UseBasicParsing -Uri $meta[0].browser_download_url -Headers $headers -OutFile $MetadataFile -TimeoutSec 30
        Invoke-WebRequest -UseBasicParsing -Uri $sig[0].browser_download_url -Headers $headers -OutFile $SignatureFile -TimeoutSec 30
    }
    $rsa = New-Object Security.Cryptography.RSACryptoServiceProvider
    try {
        $rsa.FromXmlString($publicKey)
        $bytes = [IO.File]::ReadAllBytes($MetadataFile)
        $signature = [IO.File]::ReadAllBytes($SignatureFile)
        if (-not $rsa.VerifyData($bytes, 'SHA256', $signature)) { throw 'Подпись обновления не совпала. Установка отменена.' }
    } finally { $rsa.Dispose() }
    $manifest = [Text.Encoding]::UTF8.GetString($bytes) | ConvertFrom-Json
    if ($manifest.schema -ne 1) { throw 'Неизвестный формат обновления.' }
    $localApp = Read-Version (Join-Path $InstallDir 'VERSION.txt')
    $localExtension = Read-Version (Join-Path $InstallDir 'yandex-extension/manifest.json') -Json
    $package = $null
    $kind = $null
    foreach ($name in @('app','extension')) {
        $candidate = $manifest.packages.$name
        if (-not $candidate -or $candidate.version -notmatch '^\d+\.\d+\.\d+(?:\.\d+)?$') { throw 'Некорректная версия в обновлении.' }
        $url = [Uri]$candidate.url
        $currentPrefix = "/$repository/releases/download/"
        $legacyPrefix = '/FaridKasymov/hotel-ocr-updates/releases/download/v0.12.1/'
        $currentUrl = $url.IsAbsoluteUri -and $url.AbsolutePath.StartsWith($currentPrefix, [StringComparison]::OrdinalIgnoreCase)
        $legacyUrl = $url.IsAbsoluteUri -and $url.AbsolutePath.StartsWith($legacyPrefix, [StringComparison]::OrdinalIgnoreCase)
        if (-not $url.IsAbsoluteUri -or $url.Scheme -ne 'https' -or $url.Host -ne 'github.com' -or
            (-not $currentUrl -and -not $legacyUrl) -or
            $candidate.sha256 -notmatch '^[a-fA-F0-9]{64}$' -or $candidate.size -le 0 -or $candidate.size -gt 1GB) {
            throw 'Некорректный адрес или размер обновления.'
        }
        # The signed v0.12.1 manifest predates the repository rename. The same
        # asset is published in the current repository and still checked by hash.
        if ($legacyUrl) { $candidate.url = "https://github.com/$repository/releases/download/v0.12.1/" + $url.AbsolutePath.Substring($legacyPrefix.Length) }
        $local = if ($name -eq 'app') { $localApp } else { $localExtension }
        if (-not $package -and [version]$candidate.version -gt $local) { $package=$candidate; $kind=$name }
    }
    if ($CheckOnly) { return [pscustomobject]@{Available=[bool]$package; Kind=$kind; AppVersion=$localApp.ToString(); ExtensionVersion=$localExtension.ToString()} }
    if (-not $package) {
        if (-not $NoUi) {
            $message = 'Подписанных обновлений с более новой версией нет.'
            if ($localApp -eq [version]'0.12.1') {
                $message += "`n`nПересобранный архив 0.12.1 с диагностикой установите через «Обновить из ZIP» в меню трея."
            }
            [Windows.Forms.MessageBox]::Show($message, 'Локальный OCR') | Out-Null
        }
        return
    }
    if (-not $NoUi) {
        $mb=[Math]::Round($package.size/1MB,1)
        if ([Windows.Forms.MessageBox]::Show("Доступна версия $($package.version). Скачать и установить ($mb МБ)?", 'Локальный OCR', 'YesNo', 'Question') -ne 'Yes') { return }
    }
    if (-not $PackageFile) {
        $PackageFile=Join-Path $cache 'update.zip'
        Invoke-WebRequest -UseBasicParsing -Uri $package.url -Headers @{ 'User-Agent'='HotelLocalOCR-Updater' } -OutFile $PackageFile -TimeoutSec 600
    }
    if ((Get-Item -LiteralPath $PackageFile).Length -ne $package.size -or
        (Get-FileHash -LiteralPath $PackageFile -Algorithm SHA256).Hash -ne $package.sha256) {
        throw 'Контрольная сумма или размер ZIP не совпали. Установка отменена.'
    }
    $engine=Join-Path $PSScriptRoot 'update_ocr.ps1'
    & $engine -PackageZip $PackageFile -InstallDir $InstallDir -NoUi:$NoUi -NoRestart:$NoRestart
} catch {
    if ($NoUi) { throw }
    [Windows.Forms.MessageBox]::Show("Не удалось обновить OCR: $($_.Exception.Message)`nПроверьте интернет или используйте обновление из ZIP.", 'Локальный OCR') | Out-Null
} finally {
    if ($cache -and (Test-Path -LiteralPath $cache)) { Remove-Item -LiteralPath $cache -Recurse -Force -ErrorAction SilentlyContinue }
    if ($owned) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
