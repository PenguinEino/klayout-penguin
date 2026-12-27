# SPDX-License-Identifier: GPL-3.0-or-later
# pwsh -File try.ps1 <folder of pack.py> <new folder for results>
# Run the extracted program directly. No Python, Ruby, PDK or build tree on PATH.
param([Parameter(Mandatory)][string]$Packages, [Parameter(Mandatory)][string]$Out)
$ErrorActionPreference = 'Stop'
$zips = @(Get-ChildItem -LiteralPath $Packages -Filter 'klayout-penguin-*-windows-x64.zip' -File)
if ($zips.Count -ne 1) { throw "Expected one Windows ZIP in $Packages" }
$Out = (New-Item -ItemType Directory -Path $Out).FullName
$results = (New-Item -ItemType Directory -Path "$Out\試験 結果").FullName
$place = Join-Path ([IO.Path]::GetTempPath()) ("配布 試験 " + [IO.Path]::GetRandomFileName())
New-Item -ItemType Directory -Path $place | Out-Null
$top = "$place\KLayout Penguin"
$program = "$top\KLayout Penguin.exe"
$share = "$top\klayout-penguin"
$smoke = "$share\penguin\package\smoke.py"
$tests = (Resolve-Path -LiteralPath "$PSScriptRoot\..\..\tests\test_system.py").Path

function Invoke-PenguinTest([string]$Name, [string]$Arguments) {
    $log = "$results\$Name.log"
    $errors = "$results\$Name-errors.log"
    $run = Start-Process -FilePath $program -ArgumentList $Arguments -WorkingDirectory $results -PassThru `
        -RedirectStandardOutput $log -RedirectStandardError $errors
    if (!$run.WaitForExit(600000)) {
        $run.Kill($true)
        throw "$Name timed out"
    }
    $run.WaitForExit()
    Get-Content -LiteralPath $log, $errors -Tail 40
    if ($run.ExitCode) { throw "$Name exited with $($run.ExitCode)" }
}

function Test-PenguinWindow([string]$Name, [string]$Root, [string]$TempDir, [string]$HomeDir, [switch]$DebugLogs) {
    $top = Join-Path $Root 'KLayout Penguin'
    $program = Join-Path $top 'KLayout Penguin.exe'
    $env:TEMP = $env:TMP = (New-Item -ItemType Directory "$Root\$TempDir").FullName
    $env:USERPROFILE = $env:HOME = (New-Item -ItemType Directory "$Root\$HomeDir").FullName
    $env:APPDATA = (New-Item -ItemType Directory "$env:USERPROFILE\AppData\Roaming").FullName
    $env:LOCALAPPDATA = (New-Item -ItemType Directory "$env:USERPROFILE\AppData\Local").FullName
    $options = @{}
    if ($DebugLogs) {
        $env:QT_DEBUG_PLUGINS = '1'
        $env:QT_FORCE_STDERR_LOGGING = '1'
        $options.ArgumentList = "-k ..\$Name-klayout.log -d 21"
    }
    $status = "$results\$Name-status.log"
    try {
        $window = Start-Process -FilePath $program -WorkingDirectory $top -PassThru @options `
            -RedirectStandardOutput "$Root\$Name.log" -RedirectStandardError "$Root\$Name-errors.log"
    } catch {
        "Start failed: $($_.Exception.GetType().Name) ($($_.Exception.NativeErrorCode))" | Set-Content -LiteralPath $status
        throw
    }
    $passed = $false
    $title = ''
    try {
        $end = (Get-Date).AddSeconds(90)
        # In PowerShell even [IntPtr]::Zero converts to $true.
        while (!$window.HasExited -and $window.MainWindowHandle -eq [IntPtr]::Zero -and (Get-Date) -lt $end) {
            Start-Sleep 1
            $window.Refresh()
        }
        if ($window.HasExited -or $window.MainWindowHandle -eq [IntPtr]::Zero) { throw 'No main window' }
        $title = $window.MainWindowTitle
        Start-Sleep 5
        $window.Refresh()
        if ($window.HasExited -or $window.MainWindowHandle -eq [IntPtr]::Zero -or !$window.Responding) {
            throw 'Window closed or unresponsive'
        }
        Write-Output "Window: $($window.MainWindowTitle)"
        $modules = $window.Modules.FileName
        foreach ($pattern in 'plugins\platforms\qwindows.dll', 'libpython3.*.dll', 'x64-ucrt-ruby*.dll') {
            if (!($modules -like "$top\$pattern")) { throw "Not loaded from the ZIP: $pattern" }
        }
        $passed = $true
    } finally {
        $stopped = !$window.HasExited
        if ($stopped) {
            $title = $window.MainWindowTitle
            $window.Kill($true)
        }
        # Wait for redirected streams even after an early exit.
        $window.WaitForExit()
        # A built-in Python macro can fail even when the main window opens.
        $missingModule = $false
        foreach ($file in "$Name.log", "$Name-errors.log", "$Name-klayout.log") {
            $path = Join-Path $Root $file
            if (Test-Path -LiteralPath $path -PathType Leaf) {
                $text = [IO.File]::ReadAllText($path)
                if ($text.Contains('ModuleNotFoundError')) { $missingModule = $true }
                $text.Replace($Root, '<test>').Replace($Root.Replace('\', '/'), '<test>') |
                    Set-Content -NoNewline -LiteralPath (Join-Path $results $file)
            }
        }
        if ($missingModule) { $passed = $false }
        "Passed: $passed; stopped by test: $stopped; title: $title" | Set-Content -LiteralPath $status
        'Exit: {0} (0x{0:X8})' -f $window.ExitCode | Add-Content -LiteralPath $status
        Get-Content -LiteralPath $status
    }
    if ($missingModule) { throw "ModuleNotFoundError during $Name" }
}

try {
    Write-Output "Testing $($zips[0].Name)"
    Expand-Archive -LiteralPath $zips[0].FullName -DestinationPath $place
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    Get-ChildItem Env: | Where-Object Name -Match '^(PENGUIN_|KLAYOUT|PYTHON|RUBY|GEM_|PDK|QT_|HOMEDRIVE|HOMEPATH|HOMESHARE)' |
        ForEach-Object { Remove-Item -LiteralPath "Env:$($_.Name)" }
    # As with a double click, with no arguments, and the native Windows platform plugin.
    try {
        Test-PenguinWindow launch $place '一時 ファイル' '新規 利用者'
    } catch {
        # Compare fresh profiles with and without Japanese paths. Neither retry can pass the test.
        try { Test-PenguinWindow launch-qt $place '一時 診断' '診断 利用者' -DebugLogs } catch { Write-Warning $_ }
        try {
            $base = Split-Path $place
            if ($base -cmatch '[^\x00-\x7F]') { $base = Split-Path $Out }
            if ($base -cmatch '[^\x00-\x7F]') { throw 'No ASCII test directory available' }
            $ascii = Join-Path $base ([IO.Path]::GetRandomFileName())
            New-Item -ItemType Directory $ascii | Out-Null
            try {
                Expand-Archive -LiteralPath $zips[0].FullName -DestinationPath $ascii
                Test-PenguinWindow launch-ascii $ascii temp profile -DebugLogs
            } finally {
                Remove-Item -LiteralPath $ascii -Recurse -Force
            }
        } catch { Write-Warning $_ }
        throw
    }

    # Start afresh, with deliberately wrong settings for other installations.
    $env:USERPROFILE = $env:HOME = (New-Item -ItemType Directory "$results\home").FullName
    $nowhere = "$results\nowhere"
    foreach ($key in 'KLAYOUT_HOME','KLAYOUT_PATH','KLAYOUT_PYTHONPATH','KLAYOUT_PYTHONHOME','PYTHONHOME',
                     'PYTHONPATH','GEM_HOME','GEM_PATH','RUBYLIB','PDK_ROOT','QT_PLUGIN_PATH','QT_QPA_PLATFORM_PLUGIN_PATH') {
        Set-Item "Env:$key" $nowhere
    }
    $env:PDK = 'other'
    $env:RUBYOPT = '-rnowhere'
    $env:QT_QPA_PLATFORM = 'offscreen'
    # run.lvs requires RubyGems even without any external gems installed.
    @'
require "rubygems"
root = File.expand_path("lib/ruby", File.dirname(ENV.fetch("PENGUIN_KLAYOUT"))) + "/"
source = Gem::Version.instance_method(:initialize).source_location.first
raise "RubyGems outside the ZIP" unless File.expand_path(source).start_with?(root)
File.write(File.join(__dir__, "ruby.txt"), Gem::Version.new("0.30.13").to_s)
'@ | Set-Content -LiteralPath "$results\probe.rb" -Encoding utf8NoBOM
    Invoke-PenguinTest ruby "-zz -nc -r `"$results\probe.rb`""
    if ((Get-Content -LiteralPath "$results\ruby.txt") -ne '0.30.13') { throw 'RubyGems probe failed' }
    $env:PENGUIN_SMOKE = $results
    foreach ($name in 'checks','start') {
        $flags = if ($name -eq 'checks') { '-z -r' } else { '-rm' }
        Invoke-PenguinTest $name "$flags `"$smoke`""
        $report = Get-Content -LiteralPath "$results\$name.json" -Raw | ConvertFrom-Json
        if ($report.ok -ne $true) { throw "Failed $name" }
    }
    if (!(Test-Path "$env:USERPROFILE\.klayout-penguin") -or (Test-Path "$env:USERPROFILE\.klayout") -or
        (Test-Path "$env:USERPROFILE\KLayout") -or (Test-Path $nowhere)) { throw 'Wrong settings directory' }
    Remove-Item Env:PENGUIN_SMOKE
    Invoke-PenguinTest system "-zz -nc -r `"$tests`""
    foreach ($check in 'processes','locks','files') {
        if (!(Select-String -LiteralPath "$results\system.log", "$results\system-errors.log" -SimpleMatch "PASS $check on win32" -Quiet)) {
            throw "Missing system test result for $check"
        }
    }
    if (Get-Process | Where-Object { $_.Path -eq $program }) { throw 'A child process is still running' }
} finally {
    Remove-Item -LiteralPath $place -Recurse -Force
}
Write-Output 'PASS packages'
