param(
    [ValidateRange(1, 240)][int]$Minutes = 120,
    [ValidateRange(5, 60)][int]$IntervalSeconds = 10
)

# Local-only performance sampling. Never inspect OCR requests, images, text, paths, or command lines.
$ErrorActionPreference = 'Stop'
$outputRoot = [Environment]::GetFolderPath('MyDocuments')
if (-not $outputRoot -or -not (Test-Path -LiteralPath $outputRoot)) {
    $outputRoot = $env:TEMP
}
$outputDir = Join-Path $outputRoot ('OCR-diagnostics-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
New-Item -ItemType Directory -Path $outputDir -Force | Out-Null
$systemFile = Join-Path $outputDir 'system.csv'
$processFile = Join-Path $outputDir 'processes.csv'
$eventsFile = Join-Path $outputDir 'events.csv'
$anomaliesFile = Join-Path $outputDir 'anomalies.csv'
$summaryFile = Join-Path $outputDir 'summary.txt'
$archiveFile = "$outputDir.zip"
$previousCpu = @{}
$previousTime = $null
$endTime = (Get-Date).AddMinutes($Minutes)
$slowMarkedAt = $null

function Get-PerfValue {
    param([string]$ClassName, [string]$Filter)
    try {
        if ($Filter) { Get-CimInstance -ClassName $ClassName -Filter $Filter -ErrorAction Stop }
        else { Get-CimInstance -ClassName $ClassName -ErrorAction Stop }
    }
    catch { $null }
}

function Get-SafeNumber {
    param($Value)
    if ($null -eq $Value -or $Value -eq '') { return $null }
    try { return [double]$Value } catch { return $null }
}

function Get-AverageValue {
    param([object[]]$Items, [string]$Property)
    $values = @($Items | ForEach-Object { Get-SafeNumber $_.$Property } | Where-Object { $null -ne $_ })
    if (-not $values.Count) { return 0.0 }
    return (($values | Measure-Object -Average).Average)
}

function Write-Event {
    param([string]$Event)
    [pscustomobject]@{ time = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss'); event = $Event } |
        Export-Csv -LiteralPath $eventsFile -NoTypeInformation -Encoding UTF8 -Append
}

Write-Host ''
Write-Host 'Сбор метрик OCR запущен.' -ForegroundColor Green
Write-Host '1. Теперь запустите OCR и работайте как обычно.'
Write-Host '2. Когда компьютер начнёт тормозить, вернитесь в это окно и нажмите Enter.'
Write-Host '3. Выйдите из OCR через значок в трее. Сбор продолжится ещё 2 минуты.'
Write-Host 'Нажмите Esc, если нужно закончить раньше.'
Write-Host "Папка результатов: $outputDir"
Write-Event 'start'

try {
while ((Get-Date) -lt $endTime) {
    $now = Get-Date
    $stamp = $now.ToString('yyyy-MM-dd HH:mm:ss')
    $elapsed = if ($previousTime) { [Math]::Max(1, ($now - $previousTime).TotalSeconds) } else { $IntervalSeconds }
    $previousTime = $now

    $cpu = Get-PerfValue 'Win32_PerfFormattedData_PerfOS_Processor' "Name='_Total'"
    $memory = Get-PerfValue 'Win32_PerfFormattedData_PerfOS_Memory' ''
    $disk = Get-PerfValue 'Win32_PerfFormattedData_PerfDisk_PhysicalDisk' "Name='_Total'"
    $processor = Get-PerfValue 'Win32_Processor' '' | Select-Object -First 1
    $processes = @(Get-Process -ErrorAction SilentlyContinue)
    $trayIds = @(Get-PerfValue 'Win32_Process' "Name='powershell.exe' OR Name='pwsh.exe'" |
        Where-Object { $_.CommandLine -match 'ocr_tray\.ps1' } | ForEach-Object { [int]$_.ProcessId })
    $ocr = @($processes | Where-Object {
        $_.ProcessName -match '^(LocalPassportOCR(?:\.Server)?|StartOCR|tesseract)$' -or
        $trayIds -contains $_.Id
    })
    $servers = @($processes | Where-Object { $_.ProcessName -eq 'LocalPassportOCR.Server' })
    $cpuDeltas = @{}
    foreach ($process in $processes) {
        try {
            $cpuSeconds = [double]$process.CPU
            $cpuDeltas[$process.Id] = if ($previousCpu.ContainsKey($process.Id)) {
                [Math]::Max(0, $cpuSeconds - $previousCpu[$process.Id]) * 100 / $elapsed
            } else { 0.0 }
            $previousCpu[$process.Id] = $cpuSeconds
        } catch { }
    }

    $ocrPrivate = 0.0
    $ocrWorking = 0.0
    $ocrHandles = 0
    $ocrThreads = 0
    $ocrCpuPercent = 0.0
    $serverPrivate = 0.0
    $serverHandles = 0
    $serverThreads = 0
    foreach ($process in $ocr) {
        $ocrPrivate += $process.PrivateMemorySize64 / 1MB
        $ocrWorking += $process.WorkingSet64 / 1MB
        $ocrHandles += $process.HandleCount
        $ocrThreads += $process.Threads.Count
        if ($cpuDeltas.ContainsKey($process.Id)) { $ocrCpuPercent += $cpuDeltas[$process.Id] }
    }
    foreach ($process in $servers) {
        $serverPrivate += $process.PrivateMemorySize64 / 1MB
        $serverHandles += $process.HandleCount
        $serverThreads += $process.Threads.Count
    }

    $commitPercent = $null
    $committed = Get-SafeNumber $memory.CommittedBytes
    $commitLimit = Get-SafeNumber $memory.CommitLimit
    if ($commitLimit -gt 0) { $commitPercent = [Math]::Round(100 * $committed / $commitLimit, 1) }
    $diskLatency = Get-SafeNumber $disk.AvgDisksecPerTransfer
    if ($null -ne $diskLatency) { $diskLatency = [Math]::Round(1000 * $diskLatency, 1) }

    [pscustomobject]@{
        time = $stamp
        sample_gap_seconds = [Math]::Round($elapsed, 1)
        cpu_total_percent = Get-SafeNumber $cpu.PercentProcessorTime
        cpu_clock_mhz = Get-SafeNumber $processor.CurrentClockSpeed
        cpu_max_mhz = Get-SafeNumber $processor.MaxClockSpeed
        memory_available_mb = Get-SafeNumber $memory.AvailableMBytes
        memory_commit_percent = $commitPercent
        memory_pages_input_per_sec = Get-SafeNumber $memory.PagesInputPersec
        disk_queue = Get-SafeNumber $disk.CurrentDiskQueueLength
        disk_latency_ms = $diskLatency
        process_count = $processes.Count
        ocr_process_count = $ocr.Count
        ocr_private_mb = [Math]::Round($ocrPrivate, 1)
        ocr_working_mb = [Math]::Round($ocrWorking, 1)
        ocr_handles = $ocrHandles
        ocr_threads = $ocrThreads
        ocr_cpu_percent_one_core = [Math]::Round($ocrCpuPercent, 1)
        server_process_count = $servers.Count
        server_private_mb = [Math]::Round($serverPrivate, 1)
        server_handles = $serverHandles
        server_threads = $serverThreads
        slowdown_marked = [bool]$slowMarkedAt
    } | Export-Csv -LiteralPath $systemFile -NoTypeInformation -Encoding UTF8 -Append

    $topMemory = @($processes | Sort-Object WorkingSet64 -Descending | Select-Object -First 5)
    $topCpu = @($processes | Sort-Object { if ($cpuDeltas.ContainsKey($_.Id)) { $cpuDeltas[$_.Id] } else { 0 } } -Descending | Select-Object -First 5)
    foreach ($process in @(($ocr + $topMemory + $topCpu) | Sort-Object Id -Unique)) {
        try {
            [pscustomobject]@{
                time = $stamp
                name = $process.ProcessName
                pid = $process.Id
                private_mb = [Math]::Round($process.PrivateMemorySize64 / 1MB, 1)
                working_mb = [Math]::Round($process.WorkingSet64 / 1MB, 1)
                handles = $process.HandleCount
                threads = $process.Threads.Count
                cpu_percent_one_core = if ($cpuDeltas.ContainsKey($process.Id)) { [Math]::Round($cpuDeltas[$process.Id], 1) } else { 0 }
                cpu_total_seconds = [Math]::Round([double]$process.CPU, 1)
            } | Export-Csv -LiteralPath $processFile -NoTypeInformation -Encoding UTF8 -Append
        } catch { }
    }
    for ($tick = 0; $tick -lt $IntervalSeconds * 4; $tick++) {
        try {
            if ([Console]::KeyAvailable) {
                $key = [Console]::ReadKey($true)
                if ($key.Key -eq [ConsoleKey]::Enter -and -not $slowMarkedAt) {
                    $slowMarkedAt = Get-Date
                    $endTime = $slowMarkedAt.AddMinutes(2)
                    Write-Event 'slowdown_marked'
                    Write-Host 'Отметка поставлена. Выйдите из OCR через трей; запись закончится через 2 минуты.' -ForegroundColor Yellow
                } elseif ($key.Key -eq [ConsoleKey]::Escape) {
                    $endTime = Get-Date
                    Write-Event 'manual_stop'
                    break
                }
            }
        } catch { }
        if ((Get-Date) -ge $endTime) { break }
        Start-Sleep -Milliseconds 250
    }
}
} finally {
    Write-Event 'finished'
    # Reporting is intentionally based only on counters; no OCR contents are accessed.
    $rows = @(Import-Csv -LiteralPath $systemFile -ErrorAction SilentlyContinue)
    $findings = [System.Collections.Generic.List[object]]::new()
    $streaks = @{}
    foreach ($row in $rows) {
        $checks = @(
            [pscustomobject]@{ code = 'low_memory'; active = ((Get-SafeNumber $row.memory_available_mb) -lt 1024 -and $row.memory_available_mb -ne ''); detail = 'Доступно менее 1 ГБ памяти' },
            [pscustomobject]@{ code = 'high_commit'; active = ((Get-SafeNumber $row.memory_commit_percent) -ge 90); detail = 'Занято более 90% лимита памяти' },
            [pscustomobject]@{ code = 'paging'; active = ((Get-SafeNumber $row.memory_pages_input_per_sec) -ge 30 -and (Get-SafeNumber $row.memory_available_mb) -lt 2048); detail = 'Частое чтение страниц памяти с диска' },
            [pscustomobject]@{ code = 'disk_delay'; active = ((Get-SafeNumber $row.disk_latency_ms) -ge 100 -and (Get-SafeNumber $row.disk_queue) -ge 2); detail = 'Диск отвечает дольше 100 мс при очереди запросов' },
            [pscustomobject]@{ code = 'cpu_saturation'; active = ((Get-SafeNumber $row.cpu_total_percent) -ge 95); detail = 'Процессор загружен почти полностью' },
            [pscustomobject]@{ code = 'ocr_one_core'; active = ((Get-SafeNumber $row.ocr_cpu_percent_one_core) -ge 95); detail = 'OCR непрерывно использует целое ядро процессора' },
            [pscustomobject]@{ code = 'many_ocr_processes'; active = ((Get-SafeNumber $row.ocr_process_count) -ge 10); detail = 'Одновременно запущено много процессов OCR' }
        )
        foreach ($check in $checks) {
            $code = $check.code
            if ($check.active) { $streaks[$code] = [int]$streaks[$code] + 1 }
            else { $streaks[$code] = 0 }
            if ($streaks[$code] -eq 3) {
                $findings.Add([pscustomobject]@{ time = $row.time; code = $code; detail = $check.detail })
            }
        }
        if ((Get-SafeNumber $row.sample_gap_seconds) -ge ($IntervalSeconds * 2.5)) {
            $findings.Add([pscustomobject]@{ time = $row.time; code = 'sampling_gap'; detail = 'Компьютер или счётчики задержали очередной замер' })
        }
        $clock = Get-SafeNumber $row.cpu_clock_mhz
        $maximum = Get-SafeNumber $row.cpu_max_mhz
        if ($maximum -gt 0 -and $clock -lt ($maximum * 0.5) -and (Get-SafeNumber $row.cpu_total_percent) -ge 40) {
            $streaks['low_clock'] = [int]$streaks['low_clock'] + 1
        } else { $streaks['low_clock'] = 0 }
        if ($streaks['low_clock'] -eq 3) {
            $findings.Add([pscustomobject]@{ time = $row.time; code = 'low_clock'; detail = 'Частота ЦП менее половины номинальной при нагрузке' })
        }
    }
    $ocrRows = @($rows | Where-Object { (Get-SafeNumber $_.server_process_count) -gt 0 })
    if ($ocrRows.Count -ge 36) {
        $early = @($ocrRows | Select-Object -Skip 6 -First 6)
        $late = @($ocrRows | Select-Object -Last 6)
        $earlyMemory = Get-AverageValue $early 'server_private_mb'
        $lateMemory = Get-AverageValue $late 'server_private_mb'
        $earlyThreads = Get-AverageValue $early 'server_threads'
        $lateThreads = Get-AverageValue $late 'server_threads'
        $earlyHandles = Get-AverageValue $early 'server_handles'
        $lateHandles = Get-AverageValue $late 'server_handles'
        if (($lateMemory - $earlyMemory) -ge 500) {
            $findings.Add([pscustomobject]@{ time = $ocrRows[-1].time; code = 'ocr_memory_growth'; detail = 'Память сервера OCR выросла минимум на 500 МБ за время записи' })
        }
        if (($lateThreads - $earlyThreads) -ge 30) {
            $findings.Add([pscustomobject]@{ time = $ocrRows[-1].time; code = 'ocr_thread_growth'; detail = 'Число потоков сервера OCR выросло минимум на 30 за время записи' })
        }
        if (($lateHandles - $earlyHandles) -ge 500) {
            $findings.Add([pscustomobject]@{ time = $ocrRows[-1].time; code = 'ocr_handle_growth'; detail = 'Число дескрипторов сервера OCR выросло минимум на 500 за время записи' })
        }
    }
    if ($slowMarkedAt -and $rows.Count -ge 3) {
        $lastRows = @($rows | Select-Object -Last 3)
        if (@($lastRows | Where-Object { (Get-SafeNumber $_.ocr_process_count) -gt 0 }).Count -eq 3) {
            $findings.Add([pscustomobject]@{
                time = $lastRows[-1].time
                code = 'ocr_still_running'
                detail = 'Процессы OCR ещё работают через 2 минуты после отметки; проверьте выход через трей'
            })
        }
    }
    if ($findings.Count) { $findings | Export-Csv -LiteralPath $anomaliesFile -NoTypeInformation -Encoding UTF8 }
    else { 'time,code,detail' | Set-Content -LiteralPath $anomaliesFile -Encoding UTF8 }
    $summary = @(
        'Локальная диагностика OCR',
        "Начало: $($rows[0].time)",
        "Окончание: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')",
        "Замеров: $($rows.Count)",
        "Отметка тормозов: $(if ($slowMarkedAt) { $slowMarkedAt.ToString('yyyy-MM-dd HH:mm:ss') } else { 'не поставлена' })",
        "Автоматических признаков: $($findings.Count)",
        'Признаки ориентировочные; причину следует проверять по CSV.',
        'Фото, распознанный текст, пути документов и командные строки не собирались.'
    )
    if ($findings.Count) {
        $summary += 'Обнаруженные признаки:'
        $summary += @($findings | Select-Object -First 20 | ForEach-Object { "$($_.time) — $($_.detail)" })
    } else {
        $summary += 'По заданным порогам явных аномалий не обнаружено.'
    }
    $summary | Set-Content -LiteralPath $summaryFile -Encoding UTF8
    Compress-Archive -LiteralPath @($systemFile, $processFile, $eventsFile, $anomaliesFile, $summaryFile) -DestinationPath $archiveFile -Force
    Write-Host "Готово. Один файл для отправки: $archiveFile" -ForegroundColor Green
    try { Start-Process explorer.exe -ArgumentList ('/select,"' + $archiveFile + '"') } catch { }
}
