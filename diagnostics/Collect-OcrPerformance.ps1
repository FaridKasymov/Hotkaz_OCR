param(
    [ValidateRange(1, 240)][int]$Minutes = 45,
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
$previousCpu = @{}
$previousTime = $null
$endTime = (Get-Date).AddMinutes($Minutes)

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

Write-Host "Metrics are saved locally in: $outputDir"
Write-Host "Keep this window open while OCR runs. Press Ctrl+C after the slowdown appears."

while ((Get-Date) -lt $endTime) {
    $now = Get-Date
    $stamp = $now.ToString('yyyy-MM-dd HH:mm:ss')
    $elapsed = if ($previousTime) { [Math]::Max(1, ($now - $previousTime).TotalSeconds) } else { $IntervalSeconds }
    $previousTime = $now

    $cpu = Get-PerfValue 'Win32_PerfFormattedData_PerfOS_Processor' "Name='_Total'"
    $memory = Get-PerfValue 'Win32_PerfFormattedData_PerfOS_Memory' ''
    $disk = Get-PerfValue 'Win32_PerfFormattedData_PerfDisk_PhysicalDisk' "Name='_Total'"
    $processes = @(Get-Process -ErrorAction SilentlyContinue)
    $ocr = @($processes | Where-Object { $_.ProcessName -match '^(LocalPassportOCR(?:\.Server)?|StartOCR|tesseract)$' })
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
    foreach ($process in $ocr) {
        $ocrPrivate += $process.PrivateMemorySize64 / 1MB
        $ocrWorking += $process.WorkingSet64 / 1MB
        $ocrHandles += $process.HandleCount
        $ocrThreads += $process.Threads.Count
        if ($cpuDeltas.ContainsKey($process.Id)) { $ocrCpuPercent += $cpuDeltas[$process.Id] }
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
    Start-Sleep -Seconds $IntervalSeconds
}

Write-Host "Done. Files: $systemFile and $processFile"
