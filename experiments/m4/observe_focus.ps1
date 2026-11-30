# Report only equality and whether our overlay is the receiver. No UI strings or IDs leave this process.
param([int]$OverlayProcessId)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
[Console]::WriteLine('ready')
$baseline = ''
while ($null -ne ($operation = [Console]::ReadLine())) {
    try {
        $element = [Windows.Automation.AutomationElement]::FocusedElement
        $identity = [string]::Join(',', $element.GetRuntimeId())
        if ($operation -eq 'baseline') { $baseline = $identity }
        if (-not $identity -or -not $baseline) { $status = 'unavailable' }
        elseif ($element.Current.ProcessId -eq $OverlayProcessId) { $status = 'probe_process' }
        elseif ($identity -ceq $baseline) { $status = 'stable' }
        else { $status = 'changed' }
    } catch { $status = 'unavailable' }
    [Console]::WriteLine($status)
}
