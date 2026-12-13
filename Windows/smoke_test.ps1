# A clean, disposable Windows GitHub Actions runner is required for this check.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if ($env:GITHUB_ACTIONS -cne 'true' -or $env:RUNNER_OS -cne 'Windows') {
    throw 'Use the Windows installer check workflow on a fresh hosted runner.'
}
if ($env:TEST_LOCAL_BUILD -ne 'true' -and $env:RELEASE_TAG -cnotmatch '\Av[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}\z') {
    throw 'Expected a release tag such as v0.2.0.'
}
if ($env:INSTALLER_SHA256 -cnotmatch '\A[0-9a-fA-F]{64}\z') {
    throw 'Expected a 64-character SHA-256 digest.'
}
if ($env:GITHUB_REPOSITORY -cnotmatch '\A[A-Za-z0-9-]+/[A-Za-z0-9_-][A-Za-z0-9._-]*\z') {
    throw 'Invalid repository name.'
}

$installDir = Join-Path $env:LOCALAPPDATA 'Programs\CadenceStudio'
$registration = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Cadence.LocalStudio'
if ((Test-Path -LiteralPath $installDir) -or (Test-Path -LiteralPath $registration)) {
    throw 'An existing installation would invalidate this test.'
}

function Get-CheckedDownload([string]$Url, [string]$Destination) {
    & curl.exe --proto '=https' --proto-redir '=https' --fail --location --silent --show-error --max-time 300 --retry 2 --output $Destination -- $Url
    if ($LASTEXITCODE -ne 0) {
        throw "Download failed with curl exit code $LASTEXITCODE."
    }
}

function Invoke-Setup([string]$Program, [string]$Switches) {
    $process = Start-Process -FilePath $Program -ArgumentList $Switches -PassThru
    if (-not $process.WaitForExit(360000)) {
        $process.Kill()
        throw 'Setup did not exit within six minutes.'
    }
    if ($process.ExitCode -ne 0) {
        throw "Setup exited with code $($process.ExitCode)."
    }
}

function Test-WebViewRuntime {
    $client = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
    foreach ($key in @("HKLM:\SOFTWARE\WOW6432Node\$client", "HKCU:\Software\$client")) {
        $version = Get-ItemPropertyValue -LiteralPath $key -Name pv -ErrorAction SilentlyContinue
        if ($version -and $version -ne '0.0.0.0') {
            Write-Host "WebView2 Runtime $version"
            return $true
        }
    }
    return $false
}

function Get-DialogText([int]$ProcessId) {
    # Read just the native startup error box belonging to this process.
    $condition = [System.Windows.Automation.PropertyCondition]::new(
        [System.Windows.Automation.AutomationElement]::ProcessIdProperty, $ProcessId)
    $desktop = [System.Windows.Automation.AutomationElement]::RootElement
    $windows = $desktop.FindAll([System.Windows.Automation.TreeScope]::Children, $condition)
    foreach ($window in $windows) {
        if ($window.Current.ClassName -eq '#32770') {
            $children = $window.FindAll([System.Windows.Automation.TreeScope]::Children,
                [System.Windows.Automation.Condition]::TrueCondition)
            $labels = foreach ($item in $children) { $item.Current.Name }
            $text = ($labels -join ' ') -replace '[\r\n]+', ' '
            return "Dialog $($window.Current.Name) $text"
        }
    }
}

function Test-InstalledStudio([string]$InstallDir) {
    if ($env:GITHUB_ACTIONS -ne 'true' -or $env:RUNNER_OS -ne 'Windows') {
        throw 'This probe runs only in Windows CI.'
    }
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    $probe = Join-Path $InstallDir 'StudioProbe.exe'
    $source = Join-Path $PSScriptRoot 'StudioProbe.cs'
    $refs = @('System.dll', 'System.Core.dll', 'System.Drawing.dll', 'System.Web.Extensions.dll',
              'System.Windows.Forms.dll', 'Microsoft.CSharp.dll',
              (Join-Path $InstallDir 'Microsoft.Web.WebView2.Core.dll'),
              (Join-Path $InstallDir 'Microsoft.Web.WebView2.WinForms.dll'))
    $compilerArgs = @('/nologo', '/platform:x64', '/target:exe', '/langversion:5', "/out:$probe")
    foreach ($assembly in $refs) {
        $compilerArgs += "/reference:$assembly"
    }
    if ((Test-Path $probe) -or (Test-Path "$probe.config")) {
        throw 'Unexpected existing test files.'
    }
    try {
        & $compiler @compilerArgs $source
        if ($LASTEXITCODE -ne 0) { throw 'Studio test harness compilation failed.' }
        Copy-Item -LiteralPath (Join-Path $InstallDir 'Cadence.exe.config') -Destination "$probe.config"
        $proc = Start-Process -FilePath $probe -WorkingDirectory $InstallDir -PassThru -NoNewWindow
        if (-not $proc.WaitForExit(720000)) {
            $proc.Kill()
            throw 'The Studio test harness did not close.'
        }
        if ($proc.ExitCode -ne 0) { throw 'The installed Studio form failed to transcribe.' }
    } finally {
        Remove-Item -LiteralPath $probe, "$probe.config" -ErrorAction SilentlyContinue
    }
}

function Test-CadenceWindow {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $exe = Join-Path $installDir 'Cadence.exe'
    $app = Start-Process -FilePath $exe -WorkingDirectory $installDir -WindowStyle Normal -PassThru
    try {
        $deadline = [DateTime]::UtcNow.AddSeconds(100)
        while ([DateTime]::UtcNow -lt $deadline) {
            Start-Sleep -Milliseconds 800
            $app.Refresh()
            if ($app.HasExited) {
                throw "Cadence exited during startup with code $($app.ExitCode)."
            }
            $dialog = Get-DialogText $app.Id
            if ($dialog) {
                throw "Cadence reported a startup error. $dialog"
            }
            if ($app.MainWindowHandle -ne [IntPtr]::Zero -and $app.MainWindowTitle -like '*Harbor Lights*') {
                Write-Host "The visible app window loaded $($app.MainWindowTitle)"
                if (-not $app.CloseMainWindow() -or -not $app.WaitForExit(15000)) {
                    throw 'The demo window did not close normally.'
                }
                if ($app.ExitCode -ne 0) {
                    throw "Cadence exited with code $($app.ExitCode)."
                }
                return
            }
        }
        throw "Demo title never appeared. Last window title was '$($app.MainWindowTitle)'."
    } finally {
        if (-not $app.HasExited) {
            $app.Kill()
            [void]$app.WaitForExit(5000)
        }
        $app.Dispose()
    }
}

$artifact = 'Cadence-Setup-x64.exe'
$installer = Join-Path $env:RUNNER_TEMP $artifact
if ($env:TEST_LOCAL_BUILD -ne 'true') {
    $url = "https://github.com/$env:GITHUB_REPOSITORY/releases/download/$env:RELEASE_TAG/$artifact"
    Get-CheckedDownload $url $installer
}
$actualHash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash
if ($actualHash -ne $env:INSTALLER_SHA256) {
    throw "Installer SHA-256 mismatch. Downloaded $actualHash."
}
Write-Host "Verified installer SHA-256 $actualHash"

if (-not (Test-WebViewRuntime)) {
    Write-Host 'Preparing the Microsoft WebView2 prerequisite on the temporary runner.'
    $webview = Join-Path $env:RUNNER_TEMP 'MicrosoftEdgeWebView2Setup.exe'
    Get-CheckedDownload 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' $webview
    $signature = Get-AuthenticodeSignature -LiteralPath $webview
    if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch '(^|, )CN=Microsoft Corporation(,|$)') {
        throw 'WebView2 bootstrapper signature could not be verified.'
    }
    Invoke-Setup $webview '/silent /install'
    if (-not (Test-WebViewRuntime)) {
        throw 'Microsoft WebView2 is still unavailable.'
    }
}

$uninstaller = Join-Path $installDir 'Uninstall.exe'
$python = Join-Path $installDir 'runtime\python.exe'
try {
    Invoke-Setup $installer '/S'
    $location = Get-ItemPropertyValue -LiteralPath $registration -Name InstallLocation
    if ($location -ne $installDir) {
        throw 'The installer did not register the expected per-user location.'
    }
    foreach ($file in @('Cadence.exe', 'Uninstall.exe', 'WebView2Loader.dll', 'runtime\python.exe',
                        'runtime\python312._pth', 'engine\server.py', 'engine\sample\all.wav',
                        'engine\models\nmp.onnx', 'engine\ui\index.html')) {
        if (-not (Test-Path -LiteralPath (Join-Path $installDir $file) -PathType Leaf)) {
            throw "Missing installed file $file"
        }
    }
    Write-Host 'Verified silent installation and the per-user registration.'
    $windowFailure = $null
    try {
        Test-CadenceWindow
        Test-InstalledStudio $installDir
    } catch {
        $windowFailure = $_.Exception.Message
        Write-Warning $windowFailure
    }

    # A direct engine test gives a traceback even if startup failed in the UI.
    & $python -B -s -E -X utf8 -u (Join-Path $PSScriptRoot 'smoke_test.py')
    if ($LASTEXITCODE -ne 0) {
        throw "The installed engine test failed with code $LASTEXITCODE."
    }
    if ($windowFailure) {
        throw $windowFailure
    }
} finally {
    if (Test-Path -LiteralPath $uninstaller -PathType Leaf) {
        Invoke-Setup $uninstaller '/S'
        # NSIS normally continues uninstalling from a temporary copy.
        $deadline = [DateTime]::UtcNow.AddSeconds(120)
        while ((Test-Path -LiteralPath $registration) -or (Test-Path -LiteralPath $python) -or
               (Test-Path -LiteralPath (Join-Path $installDir 'Cadence.exe'))) {
            if ([DateTime]::UtcNow -gt $deadline) {
                throw 'The silent uninstall left registered or executable files behind.'
            }
            Start-Sleep -Milliseconds 500
        }
        Write-Host 'Verified silent removal of the test installation.'
    }
}
