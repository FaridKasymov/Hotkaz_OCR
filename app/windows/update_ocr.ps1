param([string]$PackageZip, [string]$InstallDir, [switch]$NoUi, [switch]$NoRestart)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.IO.Compression.FileSystem
$lock = $null
$locked = $false
$stage = $null
$backup = $null
$changed = @()
try {
    if (-not $InstallDir) {
        $InstallDir = $PSScriptRoot
        if (-not (Test-Path -LiteralPath (Join-Path $InstallDir 'LocalPassportOCR.exe')) -and -not (Test-Path -LiteralPath (Join-Path $InstallDir 'LocalPassportOCR.Server.exe'))) {
            $choose = New-Object System.Windows.Forms.FolderBrowserDialog
            $choose.Description = 'Выберите папку установленного OCR или расширения'
            if ($choose.ShowDialog() -ne 'OK') { return }
            $InstallDir = $choose.SelectedPath
        }
    }
    $InstallDir = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
    if (-not $PackageZip) {
        $choose = New-Object System.Windows.Forms.OpenFileDialog
        $choose.Title = 'Выберите ZIP с новой версией OCR или расширения'
        $choose.Filter = 'ZIP (*.zip)|*.zip'
        if ($choose.ShowDialog() -ne 'OK') { return }
        $PackageZip = $choose.FileName
    }
    # Lock only this updater, never the OCR or browser profile.
    $lock = [Threading.Mutex]::new($false, 'Local\HotelOCRZipUpdater')
    try { $locked = $lock.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (-not $locked) { throw 'Другое обновление уже выполняется.' }
    $zip = [IO.Compression.ZipFile]::OpenRead($PackageZip)
    try {
        $entries = @($zip.Entries | ForEach-Object {
            $normalized = $_.FullName.Replace('\','/')
            if (-not $normalized.EndsWith('/')) {
                [pscustomobject]@{ FullName=$normalized; Name=$normalized.Split('/')[-1]; Length=$_.Length; ExternalAttributes=$_.ExternalAttributes; Entry=$_ }
            }
        })
        $full = @($entries | Where-Object { $_.FullName -match '(^|/)LocalPassportOCR\.exe$' })
        $isFull = $full.Count -eq 1
        if ($full.Count -gt 1) { throw 'В архиве несколько программ OCR.' }
        if ($isFull) {
            if (-not (Test-Path -LiteralPath (Join-Path $InstallDir 'LocalPassportOCR.exe'))) { throw 'Выберите папку с LocalPassportOCR.exe.' }
            $prefix = $full[0].FullName.Substring(0, $full[0].FullName.Length - 'LocalPassportOCR.exe'.Length)
            $target = $InstallDir
            $required = @('LocalPassportOCR.exe','LocalPassportOCR.Server.exe','VERSION.txt','ocr_tray.ps1','ocr_icon.ico','start_ocr.vbs','yandex-extension/manifest.json')
        } else {
            $manifests = @($entries | Where-Object { $_.FullName -match '(^|/)manifest\.json$' })
            if ($manifests.Count -ne 1) { throw 'В ZIP не найден единственный комплект расширения.' }
            $prefix = $manifests[0].FullName.Substring(0, $manifests[0].FullName.Length - 'manifest.json'.Length)
            $target = if (Test-Path -LiteralPath (Join-Path $InstallDir 'manifest.json')) { $InstallDir } else { Join-Path $InstallDir 'yandex-extension' }
            if (-not (Test-Path -LiteralPath (Join-Path $target 'manifest.json'))) { throw 'Не найдена установленная папка расширения.' }
            $required = @('manifest.json','popup.js','popup.html')
        }
        $stage = Join-Path $InstallDir ('.update-stage-' + [Guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Path $stage | Out-Null
        $files = @()
        $total = 0L
        foreach ($entry in $entries) {
            if (-not $entry.FullName.StartsWith($prefix, [StringComparison]::Ordinal)) { continue }
            $relative = $entry.FullName.Substring($prefix.Length)
            if (-not $relative) { continue }
            if ($relative -match '(^|[\\/])\.\.([\\/]|$)|:|^[/\\]' -or $relative -match '(^|/)[.]update-') { throw 'Недопустимый путь внутри ZIP.' }
            if (($entry.ExternalAttributes -shr 16 -band 0xF000) -eq 0xA000) { throw 'Символические ссылки в обновлении не поддерживаются.' }
            $dest = [IO.Path]::GetFullPath((Join-Path $stage $relative))
            if (-not $dest.StartsWith($stage + '\', [StringComparison]::OrdinalIgnoreCase)) { throw 'Недопустимый путь внутри ZIP.' }
            $total += $entry.Length
            if ($total -gt 2GB -or $files.Count -gt 10000) { throw 'Архив слишком большой.' }
            New-Item -ItemType Directory -Force (Split-Path $dest) | Out-Null
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry.Entry, $dest, $false)
            $files += $relative
        }
        foreach ($name in $required) { if (-not (Test-Path -LiteralPath (Join-Path $stage $name))) { throw "Неполный комплект: $name" } }
        $manifestPath = if ($isFull) { 'yandex-extension/manifest.json' } else { 'manifest.json' }
        $manifest = Get-Content -Raw -Encoding UTF8 (Join-Path $stage $manifestPath) | ConvertFrom-Json
        if ($manifest.name -ne 'Локальный OCR для СКАЛА' -or $manifest.manifest_version -ne 3) { throw 'ZIP не является обновлением нашего OCR.' }
    } finally { $zip.Dispose() }
    # Models and runtime DLLs are often unchanged between releases.
    # Compare before copying so backups contain only files that will be replaced.
    $files = @($files | Where-Object {
        $installed = Join-Path $target $_
        $incoming = Join-Path $stage $_
        -not (Test-Path -LiteralPath $installed) -or
        (Get-Item -LiteralPath $installed).Length -ne (Get-Item -LiteralPath $incoming).Length -or
        (Get-FileHash -LiteralPath $installed -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath $incoming -Algorithm SHA256).Hash
    })
    $backup = Join-Path $InstallDir ('.update-backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '-' + [Guid]::NewGuid().ToString('N').Substring(0,6))
    New-Item -ItemType Directory -Path $backup | Out-Null
    # Back up before stopping the application or changing any installed files.
    foreach ($relative in $files) {
        $installed = Join-Path $target $relative
        if (Test-Path -LiteralPath $installed) {
            $saved = Join-Path $backup $relative
            New-Item -ItemType Directory -Force (Split-Path $saved) | Out-Null
            Copy-Item -LiteralPath $installed -Destination $saved
        }
    }
    if ($isFull) {
        if (-not ('HotelOCR.UpdatePaths' -as [type])) {
            Add-Type -TypeDefinition @'
using System;
using System.Text;
using System.Runtime.InteropServices;
namespace HotelOCR {
 public static class UpdatePaths {
  [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
  static extern uint GetLongPathName(string path, StringBuilder buffer, uint size);
  public static string Canonical(string path) {
   if (String.IsNullOrEmpty(path)) return "";
   if (path.StartsWith(@"\\?\")) path=path.Substring(4);
   StringBuilder buffer=new StringBuilder(32768);
   uint length=GetLongPathName(path,buffer,(uint)buffer.Capacity);
   return (length>0 && length<buffer.Capacity ? buffer.ToString() : path).TrimEnd('\\').ToUpperInvariant();
  }
 }
}
'@
        }
        $exe = [HotelOCR.UpdatePaths]::Canonical((Join-Path $InstallDir 'LocalPassportOCR.exe'))
        $serverExe = [HotelOCR.UpdatePaths]::Canonical((Join-Path $InstallDir 'LocalPassportOCR.Server.exe'))
        $tray = [HotelOCR.UpdatePaths]::Canonical((Join-Path $InstallDir 'ocr_tray.ps1'))
        # Stop only the tray belonging to this installation before stopping OCR.
        Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" | ForEach-Object {
            if ($_.CommandLine -match '(?i)-File\s+(?:"([^"]+)"|(\S+))\s*$') {
                $scriptPath = if ($matches[1]) { $matches[1] } else { $matches[2] }
                if ([HotelOCR.UpdatePaths]::Canonical($scriptPath) -eq $tray) {
                    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
                }
            }
        }
        $processes = @(Get-Process -Name 'LocalPassportOCR','LocalPassportOCR.Server' -ErrorAction SilentlyContinue | Where-Object {
            try { -not $_.HasExited -and ([HotelOCR.UpdatePaths]::Canonical($_.Path) -eq $exe -or [HotelOCR.UpdatePaths]::Canonical($_.Path) -eq $serverExe) } catch { $false }
        })
        foreach ($ocrProcess in $processes) {
            if (-not $ocrProcess.HasExited) {
                $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
                & $taskkill /PID $ocrProcess.Id /T /F *> $null
            }
        }
        foreach ($ocrProcess in $processes) {
            if (-not $ocrProcess.WaitForExit(10000)) {
                if (-not $ocrProcess.HasExited) { Stop-Process -Id $ocrProcess.Id -Force -ErrorAction Stop }
                if (-not $ocrProcess.WaitForExit(5000)) { throw 'Старый процесс OCR не завершился.' }
            }
            $ocrProcess.Dispose()
        }
        $remaining = @(Get-Process -Name 'LocalPassportOCR','LocalPassportOCR.Server' -ErrorAction SilentlyContinue | Where-Object {
            try { -not $_.HasExited -and ([HotelOCR.UpdatePaths]::Canonical($_.Path) -eq $exe -or [HotelOCR.UpdatePaths]::Canonical($_.Path) -eq $serverExe) } catch { $false }
        })
        if ($remaining.Count) { throw 'Не удалось закрыть старый OCR. Закройте его и повторите обновление.' }
    }
    foreach ($relative in $files) {
        $installed = Join-Path $target $relative
        $changed += [pscustomobject]@{ Path=$relative; Existed=(Test-Path -LiteralPath $installed) }
        New-Item -ItemType Directory -Force (Split-Path $installed) | Out-Null
        Copy-Item -LiteralPath (Join-Path $stage $relative) -Destination $installed -Force
    }
    if ($isFull -and -not $NoRestart) { Start-Process -FilePath (Join-Path $InstallDir 'LocalPassportOCR.exe') -WorkingDirectory $InstallDir }
    if (-not $NoUi) {
        [Windows.Forms.MessageBox]::Show("Обновление установлено. Расширение: $($manifest.version).`n`nПерезапустите расширение кнопкой в его окне или значком обновления на странице расширений браузера.`n`nРезервная копия: $backup", 'Локальный OCR') | Out-Null
    }
} catch {
    $failure = $_.Exception.Message
    if ($backup -and $changed.Count) {
        foreach ($item in $changed) {
            $installed = Join-Path $target $item.Path
            $saved = Join-Path $backup $item.Path
            if ($item.Existed) { Copy-Item -LiteralPath $saved -Destination $installed -Force -ErrorAction SilentlyContinue }
            else { Remove-Item -LiteralPath $installed -Force -ErrorAction SilentlyContinue }
        }
    }
    if ($NoUi) { throw }
    [Windows.Forms.MessageBox]::Show("Обновление не установлено: $failure`nИзменённые файлы восстановлены из резервной копии, если замена уже началась.", 'Локальный OCR') | Out-Null
} finally {
    if ($stage -and (Test-Path -LiteralPath $stage)) { Remove-Item -LiteralPath $stage -Recurse -Force }
    if ($locked) { $lock.ReleaseMutex() }
    if ($lock) { $lock.Dispose() }
}
