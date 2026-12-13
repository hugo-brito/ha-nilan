#requires -Version 7.2
[CmdletBinding()]
param(
    [ValidateSet('clean', 'coexist')][string]$Case = 'clean',
    [ValidateSet('Start', 'Status', 'Verify', 'Stop', 'CopyPassword')][string]$Action = 'Start',
    [SecureString]$InitialPassword
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$Case = $Case.ToLowerInvariant()
$image = 'ghcr.io/home-assistant/home-assistant:2026.12.2'
$name = "ha-nilan-marketplace-lab-$Case"
$volume = "$name-config"
$secret = "$name-owner"
$scope = "v1-$Case"
$label = 'io.github.hugo-brito.ha-nilan.lab'
$port = if ($Case -eq 'clean') { 18223 } else { 18224 }
$url = "http://127.0.0.1:$port"
$helper = Join-Path $PSScriptRoot 'marketplace_smoke.py'
$client = Join-Path $PSScriptRoot 'lab_user.py'
$fixture = Join-Path (Split-Path -Parent $PSScriptRoot) 'tests' 'test_homeassistant.py'

function Invoke-Podman {
    & podman @args
    if ($LASTEXITCODE -ne 0) { throw "podman $($args[0]) failed (exit $LASTEXITCODE)." }
}

function Test-Resource($kind, $resource) {
    & podman $kind exists $resource
    if ($LASTEXITCODE -eq 0) { return $true }
    if ($LASTEXITCODE -eq 1) { return $false }
    throw "Cannot check $kind $resource."
}

function Get-LabContainer {
    if (-not (Test-Resource container $name)) { return }
    $info = (Invoke-Podman container inspect --format '{{.Id}}|{{.Image}}|{{index .Config.Labels "io.github.hugo-brito.ha-nilan.lab"}}|{{index .Config.Labels "lab-mode"}}|{{.State.Running}}' $name).Split('|')
    if ($info.Count -ne 5 -or $info[0] -notmatch '^[a-f0-9]{64}$') { throw "Invalid lab container identity at $name." }
    $mount = Invoke-Podman container inspect --format '{{range .Mounts}}{{if eq .Destination "/nilan-qa"}}{{.Type}}:{{.Name}}{{end}}{{end}}' $info[0]
    # Config.Entrypoint changed type between Podman 4 and 6; Path/Args describe the actual process on both.
    $runtime = Invoke-Podman container inspect --format '{{.HostConfig.Privileged}}|{{.HostConfig.ReadonlyRootfs}}|{{len .Mounts}}|{{.Path}}|{{json .Args}}' $info[0]
    $expected = 'false|true|3|python|["-Bu","/smoke/check.py","{0}","--lab","{1}"]' -f $Case,$info[3]
    $checks = @{
        image = $info[1] -eq $imageId; owner = $info[2] -eq $scope; mode = $info[3] -in @('setup', 'verify')
        running = $info[4] -eq 'true'; volume = $mount -eq "volume:$volume"; runtime = $runtime -eq $expected
        loopback = (Invoke-Podman port $info[0] 8123/tcp) -eq "127.0.0.1:$port"
    }
    $mismatch = @($checks.Keys | Where-Object { -not $checks[$_] })
    if ($mismatch.Count) {
        throw "Unexpected container at $name ($($mismatch -join ', ')); it was not used or stopped."
    }
    [pscustomobject]@{ Id = $info[0]; Mode = $info[3] }
}

function Invoke-LabUser($instance, $operation) {
    # Only this short-lived client gets the test password. The HA server never mounts it.
    $json = & podman run --pull=never --rm --read-only --http-proxy=false --cap-drop=ALL `
        --security-opt=no-new-privileges --network "container:$($instance.Id)" `
        --secret "$secret,type=mount,target=lab_password" -v "${client}:/qa/lab_user.py:ro" `
        --entrypoint python $image -B /qa/lab_user.py $operation
    if ($LASTEXITCODE -ne 0) { throw "Test-user client failed during $operation (exit $LASTEXITCODE)." }
    ($json -join "`n") | ConvertFrom-Json -ErrorAction Stop
}

function Get-LabStatus($instance, $operation) {
    $user = Invoke-LabUser $instance $operation
    [pscustomobject]@{
        Url = $url; Mode = $instance.Mode; Username = $user.username; Owner = $user.owner
        Version = $user.version; Created = $user.created; UserIdDigest = $user.user_id_digest
        WarningAccepted = $user.warning_accepted; GitHubConnected = $user.github_connected
    }
}

function Wait-Frontend {
    $deadline = (Get-Date).AddSeconds(90)
    do {
        try {
            $page = Invoke-WebRequest -Uri "$url/" -NoProxy -TimeoutSec 3 -SkipHttpErrorCheck
            if ($page.StatusCode -eq 200 -and $page.Content -match 'Home Assistant') { return }
        } catch [System.Net.Http.HttpRequestException] {
            # The loopback port can be published before HA starts accepting requests.
        } catch [System.Threading.Tasks.TaskCanceledException] {
            # A starting frontend may not answer the first request before its deadline.
        }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    throw "Home Assistant did not become ready at $url within 90 seconds."
}

if (-not (Test-Resource image $image)) { throw "Missing pinned image. Run: podman pull $image" }
$imageId = Invoke-Podman image inspect --format '{{.Id}}' $image
$hasVolume = Test-Resource volume $volume
$hasSecret = Test-Resource secret $secret
if ($hasVolume -ne $hasSecret) { throw 'Incomplete lab volume/secret pair; not replacing either resource.' }
if ($hasVolume) {
    $storage = Invoke-Podman volume inspect --format '{{.Driver}}|{{len .Options}}|{{index .Labels "io.github.hugo-brito.ha-nilan.lab"}}' $volume
    $owner = Invoke-Podman secret inspect --format '{{index .Spec.Labels "io.github.hugo-brito.ha-nilan.lab"}}' $secret
    if ($storage -ne "local|0|$scope" -or $owner -ne $scope) { throw 'Refusing a volume or secret not owned by this lab.' }
}
if ($InitialPassword -and ($Action -ne 'Start' -or $hasSecret)) {
    throw 'InitialPassword is only for the first Start of a new profile; existing passwords are never reset.'
}
$instance = Get-LabContainer
if ($instance -and -not $hasVolume) { throw 'Running container does not have the expected lab resources.' }

if ($Action -eq 'Stop') {
    if ($instance) { Invoke-Podman stop --time 60 $instance.Id | Out-Null }
    Write-Output "Stopped or already stopped: $name. No volume or secret was removed."
    return
}
if ($Action -eq 'CopyPassword') {
    if (-not $hasSecret) { throw 'Start the lab first.' }
    if ($IsWindows) {
        if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne 'STA') {
            throw 'Private clipboard copy requires STA. Start pwsh -STA and retry; nothing was copied.'
        }
        Add-Type -AssemblyName System.Windows.Forms
    }
    $password = Invoke-Podman run --pull=never --rm --network none --read-only --log-driver=none --cap-drop=ALL `
        --security-opt=no-new-privileges --secret "$secret,type=mount,target=lab_password" `
        --entrypoint cat $image /run/secrets/lab_password
    try {
        if ($password -isnot [string] -or $password -notmatch '\A[\x20-\x7E]{20,128}\z') {
            throw 'Unexpected lab password format; nothing was copied.'
        }
        if ($IsWindows) {
            # Publish the opt-out and Unicode text as one item; never briefly publish unmarked text.
            $item = [Windows.Forms.DataObject]::new()
            $marker = [IO.MemoryStream]::new([byte[]]@(1))
            try {
                $item.SetData('ExcludeClipboardContentFromMonitorProcessing', $false, $marker)
                $item.SetText($password, [Windows.Forms.TextDataFormat]::UnicodeText)
                [Windows.Forms.Clipboard]::SetDataObject($item, $true)
            } finally { $marker.Dispose() }
        } else {
            Set-Clipboard -Value $password
        }
    } finally { Remove-Variable password }
    Write-Output "Copied the local HA test password for cts400tester ($Case) to your clipboard."
    return
}
if ($Action -eq 'Status') {
    if (-not $instance) { Write-Output "$name is stopped; saved profile exists: $hasVolume."; return }
    Get-LabStatus $instance status
    return
}
foreach ($source in @($helper, $client, $fixture)) {
    if (-not (Test-Path -LiteralPath $source -PathType Leaf)) { throw "Missing required lab tool: $source" }
}
if (-not $hasVolume) {
    if ($Action -ne 'Start') { throw 'Start and authorize the dedicated lab first.' }
    $password = if ($InitialPassword) { ConvertFrom-SecureString $InitialPassword -AsPlainText } else {
        [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
    }
    if ($password -notmatch '\A[\x20-\x7E]{20,128}\z') { throw 'Use a test-only password of 20 to 128 printable ASCII characters.' }
    try {
        Invoke-Podman volume create --label "$label=$scope" $volume | Out-Null
        $password | & podman secret create --label "$label=$scope" $secret - | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not create the lab-only secret; preserved volume $volume." }
    } finally { Remove-Variable password }
}
if ($instance -and $instance.Mode -ne 'setup') { throw 'A verification run is already active. Use Status; do not interrupt it.' }
if ($Action -eq 'Verify') {
    if (-not $instance) { throw 'Run Start first; confirm the test account and GitHub connection before Verify.' }
    $state = Invoke-LabUser $instance status
    if (-not $state.warning_accepted -or -not $state.github_connected) {
        throw "Setup still running at $url. The test user must accept the Marketplace warning and connect GitHub first."
    }
    Invoke-Podman stop --time 60 $instance.Id | Out-Null
}
$mode = if ($Action -eq 'Verify') { 'verify' } else { 'setup' }
$run = @('run', '--pull=never', '--rm', '--name', $name, '--read-only', '--http-proxy=false',
         '--cap-drop=ALL', '--security-opt=no-new-privileges', '--stop-signal=SIGINT', '--stop-timeout=60',
         '--tmpfs', '/tmp:rw,size=256m', '--label', "$label=$scope", '--label', "lab-mode=$mode",
         '-p', "127.0.0.1:${port}:8123", '-v', "${volume}:/nilan-qa:nocopy",
         '-v', "${helper}:/smoke/check.py:ro", '-v', "${fixture}:/smoke/test_homeassistant.py:ro",
         '--entrypoint', 'python')
$program = @($image, '-Bu', '/smoke/check.py', $Case, '--lab', $mode)
if ($Action -eq 'Verify') {
    Write-Output "Verify in the existing test browser at $url/marketplace. Only the checker's PASS counts."
    Invoke-Podman @run @program
    return
}
if (-not $instance) {
    Invoke-Podman @run -d @program | Out-Null
    $instance = Get-LabContainer
    if (-not $instance) { throw 'The lab did not stay running. Check Podman before retrying.' }
}
Wait-Frontend
Get-LabStatus $instance onboard
