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

try {
    Write-Output "Testing $($zips[0].Name)"
    Expand-Archive -LiteralPath $zips[0].FullName -DestinationPath $place
    $env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
    Get-ChildItem Env: | Where-Object Name -Match '^(PENGUIN_|KLAYOUT|PYTHON|RUBY|GEM_|PDK|QT_|HOMEDRIVE|HOMEPATH|HOMESHARE)' |
        ForEach-Object { Remove-Item -LiteralPath "Env:$($_.Name)" }
    $env:TEMP = $env:TMP = (New-Item -ItemType Directory "$place\一時 ファイル").FullName
    $env:USERPROFILE = $env:HOME = (New-Item -ItemType Directory "$place\新規 利用者").FullName
    $env:APPDATA = (New-Item -ItemType Directory "$env:USERPROFILE\AppData\Roaming").FullName
    $env:LOCALAPPDATA = (New-Item -ItemType Directory "$env:USERPROFILE\AppData\Local").FullName
    # As with a double click, with no arguments, and the native Windows platform plugin.
    $window = Start-Process -FilePath $program -WorkingDirectory $top -PassThru
    try {
        $end = (Get-Date).AddSeconds(90)
        # In PowerShell even [IntPtr]::Zero converts to $true.
        while (!$window.HasExited -and $window.MainWindowHandle -eq [IntPtr]::Zero -and (Get-Date) -lt $end) {
            Start-Sleep 1
            $window.Refresh()
        }
        if ($window.HasExited -or $window.MainWindowHandle -eq [IntPtr]::Zero) { throw 'No main window' }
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
    } finally {
        if (!$window.HasExited) { $window.Kill($true); $window.WaitForExit() }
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
