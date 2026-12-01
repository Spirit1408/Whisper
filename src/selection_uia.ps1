# Only inspect the native document HWND validated by the parent. Output uses the private pipe.
param([long]$Field, [int]$ExpectedProcess, [int]$Units, [int]$Start)
$ErrorActionPreference = 'Stop'
try {
    Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
    $type = [Windows.Automation.AutomationElement]
    $element = $type::FromHandle([IntPtr]::new($Field))
    $password = $element.GetCurrentPropertyValue($type::IsPasswordProperty, $true)
    if (($password -isnot [bool]) -or $password -or $element.Current.ProcessId -ne $ExpectedProcess -or
        $element.Current.NativeWindowHandle -ne $Field -or -not $element.Current.IsEnabled) { exit 2 }
    $pattern = $null
    if (-not $element.TryGetCurrentPattern([Windows.Automation.TextPattern]::Pattern, [ref]$pattern)) {
        Write-Output 'no-pattern'
        exit 0
    }
    $ranges = $pattern.GetSelection()
    if ($ranges.Length -ne 1 -or $Units -lt 1 -or $Units -gt 1024) { exit 2 }
    # Compare both UIA endpoints to native offsets without retrieving the document prefix.
    # Providers that count characters differently fail closed.
    if ($Start -lt 0 -or $Start -gt 65536) { exit 2 }
    $ep = [Windows.Automation.Text.TextPatternRangeEndpoint]
    $unit = [Windows.Automation.Text.TextUnit]::Character
    $anchor = $pattern.DocumentRange.Clone()
    $anchor.MoveEndpointByRange($ep::End, $anchor, $ep::Start)
    if ($Start -and $anchor.MoveEndpointByUnit($ep::End, $unit, $Start) -ne $Start) { exit 2 }
    if ($anchor.CompareEndpoints($ep::End, $ranges[0], $ep::Start) -ne 0) { exit 2 }
    if ($anchor.MoveEndpointByUnit($ep::End, $unit, $Units) -ne $Units -or
        $anchor.CompareEndpoints($ep::End, $ranges[0], $ep::End) -ne 0) { exit 2 }
    $value = $ranges[0].GetText($Units + 1)
    if ($value.Length -ne $Units) { exit 2 }
    Write-Output ('text ' + [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($value)))
} catch { exit 2 }
