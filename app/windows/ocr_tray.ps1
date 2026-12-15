$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$url = 'http://127.0.0.1:8765/'
$mutex = [System.Threading.Mutex]::new($false, 'Local\HotelPassportOCRTray8765')
$ownsMutex = $false
$icon = $null
$timer = $null
$script:ocrProcess = $null
$script:context = $null

try {
    try { $ownsMutex = $mutex.WaitOne(0, $false) }
    catch [System.Threading.AbandonedMutexException] { $ownsMutex = $true }
    if (-not $ownsMutex) {
        if (-not $env:OCR_NO_BROWSER) { Start-Process $url }
        return
    }

    $exe = Join-Path $PSScriptRoot 'LocalPassportOCR.Server.exe'
    if (-not (Test-Path -LiteralPath $exe)) {
        [System.Windows.Forms.MessageBox]::Show('Не найден сервер LocalPassportOCR.Server.exe. Распакуйте весь комплект в одну папку.', 'Локальный OCR') | Out-Null
        return
    }

    $script:context = New-Object System.Windows.Forms.ApplicationContext
    $menu = New-Object System.Windows.Forms.ContextMenuStrip
    $openItem = $menu.Items.Add('Открыть OCR')
    $logsItem = $menu.Items.Add('Открыть папку диагностики')
    $logsItem.Add_Click({
        $logsDir = Join-Path $env:LOCALAPPDATA 'HotkazOCR\logs'
        New-Item -ItemType Directory -Force -Path $logsDir | Out-Null
        Start-Process explorer.exe -ArgumentList ('"' + $logsDir + '"')
    })
    $onlineItem = $menu.Items.Add('Проверить обновления')
    $onlineItem.Add_Click({ Start-Process wscript.exe -ArgumentList ('"' + (Join-Path $PSScriptRoot 'check_updates.vbs') + '"') })
    $updateItem = $menu.Items.Add('Обновить из ZIP')
    $updateItem.Add_Click({ Start-Process wscript.exe -ArgumentList ('"' + (Join-Path $PSScriptRoot 'update_ocr.vbs') + '"') })
    $exitItem = $menu.Items.Add('Выйти и остановить OCR')
    $openItem.Add_Click({ Start-Process $url })
    $exitItem.Add_Click({ $script:context.ExitThread() })

    $icon = New-Object System.Windows.Forms.NotifyIcon
    $icon.Icon = [System.Drawing.Icon]::new((Join-Path $PSScriptRoot 'ocr_icon.ico'))
    $icon.Text = 'Локальный OCR паспортов'
    $icon.ContextMenuStrip = $menu
    $icon.Add_DoubleClick({ Start-Process $url })
    $icon.Visible = $true

    $script:ocrProcess = Start-Process -FilePath $exe -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
    $timer = New-Object System.Windows.Forms.Timer
    $timer.Interval = 1000
    $timer.Add_Tick({
        if ($script:ocrProcess.HasExited) {
            [System.Windows.Forms.MessageBox]::Show('OCR stopped. Check whether another copy is already running.', 'Local OCR') | Out-Null
            $script:context.ExitThread()
        }
    })
    $timer.Start()

    # Wait for the local server before opening the page. Never send passport data here.
    for ($attempt = 0; $attempt -lt 80; $attempt++) {
        if ($script:ocrProcess.HasExited) { break }
        $client = $null
        try {
            $client = New-Object System.Net.Sockets.TcpClient
            $client.Connect('127.0.0.1', 8765)
            $client.Close()
            if (-not $env:OCR_NO_BROWSER) { Start-Process $url }
            break
        } catch {
            Start-Sleep -Milliseconds 250
        } finally {
            if ($client) { $client.Dispose() }
        }
    }
    [System.Windows.Forms.Application]::Run($script:context)
} catch {
    [System.Windows.Forms.MessageBox]::Show("Could not start Local OCR: $($_.Exception.Message)", 'Local OCR') | Out-Null
    exit 1
} finally {
    if ($timer) { $timer.Stop(); $timer.Dispose() }
    if ($icon) { $icon.Visible = $false; $icon.Dispose() }
    if ($script:ocrProcess -and -not $script:ocrProcess.HasExited) {
        $taskkill = Join-Path $env:SystemRoot 'System32\taskkill.exe'
        & $taskkill /PID $script:ocrProcess.Id /T /F *> $null
        if (-not $script:ocrProcess.HasExited) { $script:ocrProcess.Kill() }
        $script:ocrProcess.WaitForExit(10000) | Out-Null
    }
    if ($ownsMutex) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
