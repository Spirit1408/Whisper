# Exercise only the newly launched RC and its disposable profile.
param([Parameter(Mandatory)][string]$Exe, [Parameter(Mandatory)][string]$TestDirectory, [switch]$Smart, [switch]$Gpu)
$ErrorActionPreference = 'Stop'
$profilePath = [IO.Path]::GetFullPath($TestDirectory)
if (!(Test-Path -LiteralPath (Join-Path $profilePath 'm6-test-profile'))) { throw 'Expected a synthetic profile' }
$env:TEMP = $profilePath
$env:TMP = $profilePath
$env:LOCALAPPDATA = $profilePath
if (!$Gpu) {
    $env:HF_HOME = Join-Path $profilePath 'empty-cache'
    $env:HF_HUB_CACHE = Join-Path $env:HF_HOME 'hub'
}
$env:PATH = "$env:SystemRoot\System32;$env:SystemRoot"
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,System.Drawing
$env:QT_ACCESSIBILITY = '1'
Add-Type -TypeDefinition @"
using System;
using System.Diagnostics;
using System.Text;
using System.Runtime.InteropServices;
public class RcWindow {
    delegate bool Visit(IntPtr h, IntPtr data);
    [DllImport("user32.dll")] static extern bool EnumThreadWindows(uint id, Visit callback, IntPtr data);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder b, int n);
    [DllImport("user32.dll")]
    static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")]
    static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr w, IntPtr l, uint flags, uint ms, out IntPtr result);
    public static IntPtr WindowIcon(IntPtr window) {
        IntPtr icon;
        SendMessageTimeout(window, 0x7f, (IntPtr)1, IntPtr.Zero, 2, 1000, out icon); // WM_GETICON, ICON_BIG
        return icon;
    }
    public static void Return(IntPtr h) {
        PostMessage(h, 0x100, (IntPtr)13, IntPtr.Zero);
        PostMessage(h, 0x101, (IntPtr)13, IntPtr.Zero);
    }
    public static IntPtr Find(int pid) {
        IntPtr found = IntPtr.Zero;
        foreach (ProcessThread t in Process.GetProcessById(pid).Threads) {
            EnumThreadWindows((uint)t.Id, delegate(IntPtr h, IntPtr data) {
                var text = new StringBuilder(128);
                GetWindowText(h, text, text.Capacity);
                if (text.ToString().StartsWith("Local Input")) { found = h; return false; }
                return true;
            }, IntPtr.Zero);
            if (found != IntPtr.Zero) break;
        }
        return found;
    }
}
"@
$tree = [Windows.Automation.TreeScope]::Descendants
function Element($parent, $name) {
    $condition = [Windows.Automation.PropertyCondition]::new([Windows.Automation.AutomationElement]::NameProperty, $name)
    $parent.FindFirst($tree, $condition)
}
function Find-Button($parent, $name) {
    foreach ($e in $parent.FindAll($tree, [Windows.Automation.Condition]::TrueCondition)) {
        if ($e.Current.Name -eq $name) { return $e }
    }
    $count = $parent.FindAll($tree, [Windows.Automation.Condition]::TrueCondition).Count
    throw "Missing button: $name (owned UI elements: $count)"
}
function Invoke-Button($parent, $name) {
    $e = Find-Button $parent $name
    $action = $null
    if ($e.TryGetCurrentPattern([Windows.Automation.InvokePattern]::Pattern, [ref]$action)) { $action.Invoke() }
    elseif ($e.TryGetCurrentPattern([Windows.Automation.TogglePattern]::Pattern, [ref]$action)) { $action.Toggle() }
    else { throw "Unavailable action: $name" }
    Start-Sleep -Milliseconds 250
}
function Text-Field($parent, $name, $expectedValue = $null) {
    foreach ($e in $parent.FindAll($tree, [Windows.Automation.Condition]::TrueCondition)) {
        if ($e.Current.Name -ne $name) { continue }
        $value = $null
        if ($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern, [ref]$value) -and
                !$value.Current.IsReadOnly -and ($null -eq $expectedValue -or $expectedValue -eq $value.Current.Value)) {
            return $value
        }
    }
}
function Open-Window {
    $info = [Diagnostics.ProcessStartInfo]::new($Exe, ('--profile-dir "' + $profilePath + '"'))
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $script:child = [Diagnostics.Process]::Start($info)
    $until = [datetime]::UtcNow.AddSeconds(20)
    while ([datetime]::UtcNow -lt $until) {
        $script:child.Refresh()
        if ($script:child.HasExited) { throw "Launcher exited: $($script:child.ExitCode)" }
        $hwnd = [RcWindow]::Find($script:child.Id)
        if ($hwnd -ne [IntPtr]::Zero) {
            $root = [Windows.Automation.AutomationElement]::FromHandle($hwnd)
            return $root
        }
        Start-Sleep -Milliseconds 200
    }
    throw "Workspace window timed out (profile DB: $(Test-Path (Join-Path $profilePath 'artifacts.sqlite3')))"
}
try {
    $root = Open-Window
    $handle = [RcWindow]::WindowIcon([RcWindow]::Find($script:child.Id))
    if ($handle -eq [IntPtr]::Zero) { throw 'Missing native workspace icon' }
    $actual = [Drawing.Icon]::FromHandle($handle).ToBitmap()
    $source = [Drawing.Icon]::new((Join-Path (Split-Path $Exe) 'src/local-ai-input.ico'), $actual.Size)
    $expected = $source.ToBitmap()
    try {
        $difference = 0
        for ($y = 0; $y -lt $actual.Height; $y++) {
            for ($x = 0; $x -lt $actual.Width; $x++) {
                $a = $actual.GetPixel($x, $y)
                $b = $expected.GetPixel($x, $y)
                $difference += [Math]::Abs($a.A - $b.A)
                if ($a.A -gt 127 -and $b.A -gt 127) {
                    $difference += [Math]::Abs($a.R - $b.R) + [Math]::Abs($a.G - $b.G) + [Math]::Abs($a.B - $b.B)
                }
            }
        }
        if ($difference / (4 * $actual.Width * $actual.Height) -gt 8) { throw 'Native window icon differs from ICO' }
    } finally {
        $expected.Dispose()
        $source.Dispose()
        $actual.Dispose()
    }
    Write-Output 'PASS native workspace window icon matches packaged ICO'
    if ($Gpu) {
        $log = Join-Path $profilePath 'app-technical.log'
        $until = [datetime]::UtcNow.AddSeconds(60)
        do {
            $events = Get-Content -LiteralPath $log -ErrorAction SilentlyContinue
            if ($events -match 'stt_or_hotkey_start_failed' -or $script:child.HasExited) { throw 'EXE Whisper startup failed' }
            if ($events -match 'Model loaded and warmed up') { break }
            Start-Sleep -Milliseconds 250
        } until ([datetime]::UtcNow -ge $until)
        if (!($events -match 'Model loaded and warmed up')) { throw 'EXE Whisper warm-up timed out' }
        Write-Output 'PASS cached Whisper inference during normal GPU startup in LocalAIInput.exe'
    }
    if ($Smart) {
        Invoke-Button $root 'Models'
        $until = [datetime]::UtcNow.AddSeconds(20)
        while (!(Find-Button $root 'Load model').Current.IsEnabled) {
            if ([datetime]::UtcNow -ge $until) { throw 'Local model readiness timed out' }
            Start-Sleep -Milliseconds 200
        }
    }
    Invoke-Button $root 'Input workspace'
    (Text-Field $root 'Manual editor').SetValue('Synthetic release note 418.')
    Invoke-Button $root 'Preview result'
    $until = [datetime]::UtcNow.AddSeconds(10)
    do {
        $value = Text-Field $root 'Editor' 'Synthetic release note 418.'
        if ($value) { break }
        Start-Sleep -Milliseconds 200
    } until ([datetime]::UtcNow -ge $until)
    if ([datetime]::UtcNow -ge $until) { throw 'Manual preview did not reach editor' }
    if ($Smart) {
        # Preview may already contain Original while the saved result is still pending.
        $runtime = Join-Path (Split-Path $Exe) 'python.exe'
        @'
import sqlite3, sys, time
from contextlib import closing
from pathlib import Path
db = (Path(sys.argv[1]) / "artifacts.sqlite3").as_posix()
with closing(sqlite3.connect("file:" + db + "?mode=ro", uri=True)) as conn:
    for _ in range(120):
        if conn.execute("SELECT count(*) FROM results WHERE preset_id='strict'").fetchone()[0]:
            break
        time.sleep(0.1)
    else:
        raise SystemExit(1)
'@ | & $runtime -B - $profilePath
        if ($LASTEXITCODE) { throw 'Smart result was not committed' }
    }
    Write-Output "PASS EXE manual preview (Smart=$Smart)"
    if (!$Smart) {
        $value.SetValue('Edited synthetic entry 418.')
        Invoke-Button $root 'Save edit'
        Invoke-Button $root 'Add to favorites'
        Invoke-Button $root 'Favorites'
        (Text-Field $root 'Search artifacts').SetValue('418')
        Start-Sleep -Milliseconds 500
        if (!(Element $root 'Edited synthetic entry 418.')) { throw 'Edited favorite not found' }
        Invoke-Button $root 'Move to trash'
        Invoke-Button $root 'Trash'
        $card = Element $root 'Edited synthetic entry 418.'
        if (!$card) { throw 'Trash entry unavailable' }
        $card.SetFocus()
        [RcWindow]::Return([RcWindow]::Find($script:child.Id))
        Start-Sleep -Milliseconds 250
        Invoke-Button $root 'Restore'
        Write-Output 'PASS EXE version edit, favorite search, trash and restore'
    }
    $script:child.Kill()
    $script:child.WaitForExit()
    $root = Open-Window
    if (!(Find-Button $root 'Artifacts')) { throw 'Relaunch failed' }
    Write-Output 'PASS EXE relaunch after process interruption'
} finally {
    if ($script:child -and !$script:child.HasExited) {
        $script:child.Kill()
        $script:child.WaitForExit()
    }
}
