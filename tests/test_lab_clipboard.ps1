#requires -Version 7.2
[CmdletBinding()]
param([switch]$DisposableClipboard)

$ErrorActionPreference = 'Stop'
if (-not $IsWindows -or -not $DisposableClipboard) {
    throw 'This Windows test replaces the clipboard. Run only on an isolated clipboard with -DisposableClipboard.'
}
if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne 'STA') { throw 'Run pwsh -STA.' }

$sample = "test-only-$([guid]::NewGuid().ToString('N'))"
function podman {
    $global:LASTEXITCODE = 0
    switch ("$($args[0]) $($args[1])") {
        'image exists' { return }
        'volume exists' { return }
        'secret exists' { return }
        'container exists' { $global:LASTEXITCODE = 1; return }
        'image inspect' { return ('a' * 64) }
        'volume inspect' { return 'local|0|v1-clean' }
        'secret inspect' { return 'v1-clean' }
        'run --pull=never' {
            if ($args[-1] -ne '/run/secrets/lab_password') { throw 'Unexpected test secret request.' }
            return $sample
        }
        default { throw 'Unexpected Podman invocation in the clipboard test.' }
    }
}

$lab = Join-Path (Split-Path -Parent $PSScriptRoot) 'tools' 'marketplace-lab.ps1'
Add-Type -AssemblyName System.Windows.Forms
$output = & $lab -Case clean -Action CopyPassword
if (($output -join "`n").Contains($sample)) { throw 'CopyPassword printed the sample.' }
$item = [Windows.Forms.Clipboard]::GetDataObject()
if ($null -eq $item -or -not $item.GetDataPresent('ExcludeClipboardContentFromMonitorProcessing', $false)) {
    throw 'Pasteable content was published without the Windows history and sync exclusion.'
}
if ($sample -cne [Windows.Forms.Clipboard]::GetText([Windows.Forms.TextDataFormat]::UnicodeText)) {
    throw 'The private clipboard item did not retain the exact test text.'
}
'PASS: exact test text is pasteable, marked private, and not printed.'
