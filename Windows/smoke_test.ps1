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

function Test-CadenceWindow {
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $exe = Join-Path $installDir 'Cadence.exe'
    # Only this hosted test process gets a WebView2 automation port. Nothing
    # is added to the app, the user's profile, or the installed interpreter.
    $wheel = Join-Path $env:RUNNER_TEMP 'websocket_client-1.8.0-py3-none-any.whl'
    Get-CheckedDownload 'https://files.pythonhosted.org/packages/5a/84/44687a29792a70e111c5c477230a72c4b957d88d16141199bf9acb7537a3/websocket_client-1.8.0-py3-none-any.whl' $wheel
    if ((Get-FileHash -LiteralPath $wheel -Algorithm SHA256).Hash -ne '17b44cc997f5c498e809b22cdf2d9c7a9e71c02c8cc2b6c56e7c2d1239bfa526') {
        throw 'Unexpected test client hash.'
    }
    $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
    $listener.Start()
    $port = $listener.LocalEndpoint.Port
    $listener.Stop()
    $launch = [System.Diagnostics.ProcessStartInfo]::new($exe)
    $launch.UseShellExecute = $false
    $launch.WorkingDirectory = $installDir
    $launch.EnvironmentVariables['WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS'] = "--remote-debugging-port=$port"
    $app = [System.Diagnostics.Process]::Start($launch)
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
                $filter = "ParentProcessId = $($app.Id) AND Name = 'python.exe'"
                $children = @(Get-CimInstance -ClassName Win32_Process -Filter $filter)
                if ($children.Count -ne 1 -or $children[0].ExecutablePath -ne $python -or
                    $children[0].CommandLine -notmatch '--session\s+"([^"]+)"') {
                    throw 'Could not identify the private session of the launched engine.'
                }
                $session = $Matches[1]
                $filter = "ParentProcessId = $($app.Id) AND Name = 'msedgewebview2.exe'"
                $browsers = @(Get-CimInstance -ClassName Win32_Process -Filter $filter)
                $configured = @($browsers | Where-Object { $_.CommandLine -like "*--remote-debugging-port=$port*" })
                Write-Host "Found $($browsers.Count) WebView2 hosts, $($configured.Count) with the requested test port."
                if ((Split-Path -Parent $session) -ne [IO.Path]::GetTempPath().TrimEnd('\') -or
                    (Split-Path -Leaf $session) -cnotmatch '\ACadence-[a-f0-9]{32}\z') {
                    throw 'Unexpected engine session layout.'
                }
                & $python -B -s -E -X utf8 -u (Join-Path $PSScriptRoot 'smoke_test.py') --ui $port $session $wheel
                if ($LASTEXITCODE -ne 0) {
                    $child = Get-Process -Id $children[0].ProcessId -ErrorAction SilentlyContinue
                    if ($child) {
                        Write-Warning "Engine still running. CPU seconds $([math]::Round($child.CPU,1)), memory $([int]($child.WorkingSet64/1MB)) MB."
                    } else {
                        Write-Warning 'The desktop engine exited during the UI check.'
                    }
                    throw 'WebView transcription failed. See the last visible stage above.'
                }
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
