# Drehmal: APOTHEOSIS - Russian translation. Install and update (Windows, PowerShell):
#
#   irm https://github.com/v1adicke/drehmal-ru/releases/latest/download/install.ps1 | iex
#
# Puts a pinned uv (sha256-checked) into %LOCALAPPDATA%\drehmal-ru without touching PATH,
# downloads this release's wheel (sha256-checked) and runs drehmal-ru; uv installs Python 3.14
# into the same folder. Running the same line again is the update.
# Arguments: $env:DREHMAL_RU_ARGS = '--game-dir "D:\Games\Drehmal"'; irm ... | iex
# (they apply to that one run).
# ASCII only: Windows PowerShell 5.1 may decode a downloaded script as Latin-1, so the Russian
# messages are written as \u escapes.
# Under `irm | iex` this runs in the player's own PowerShell session: everything happens inside
# one script block, and the environment, console encoding and TLS setting are put back after it.

& {
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

$Tag = '@TAG@'
$Version = '@VERSION@'
$WheelSha256 = '@WHEEL_SHA256@'
$Repo = 'v1adicke/drehmal-ru'
$UvVersion = '0.12.23'

function Msg([string]$Text) { [regex]::Unescape($Text) }

function Get-Checked([string]$Url, [string]$Dest, [string]$Sha256) {
    if ((Test-Path $Dest) -and ((Get-FileHash $Dest -Algorithm SHA256).Hash -eq $Sha256.ToUpper())) { return }
    New-Item -ItemType Directory -Force -Path (Split-Path $Dest) | Out-Null
    $part = "$Dest.$PID.part"  # this process's own: two runs may share the cache
    for ($i = 1; $i -le 3; $i++) {
        try { Invoke-WebRequest -UseBasicParsing -Uri $Url -OutFile $part; break }
        catch { if ($i -eq 3) { throw ((Msg '\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u043a\u0430\u0447\u0430\u0442\u044c {0}: {1}') -f $Url, $_) }; Start-Sleep -Seconds (2 * $i) }
    }
    if (-not (Test-Path $part) -or (Get-FileHash $part -Algorithm SHA256).Hash -ne $Sha256.ToUpper()) {
        Remove-Item $part -Force
        throw ((Msg '\u0424\u0430\u0439\u043b {0} \u043d\u0435 \u0441\u043e\u0432\u043f\u0430\u0434\u0430\u0435\u0442 \u0441 \u043e\u0436\u0438\u0434\u0430\u0435\u043c\u044b\u043c (sha256)') -f $Url)
    }
    Move-Item -Force $part $Dest
}

$Keep = @{}
foreach ($k in 'UV_PYTHON_INSTALL_DIR', 'UV_TOOL_DIR', 'UV_CACHE_DIR', 'UV_PYTHON_PREFERENCE', 'PYTHONUTF8') {
    $Keep[$k] = [Environment]::GetEnvironmentVariable($k)
}
$Keep['DREHMAL_RU_ARGS'] = $null  # the arguments are for this run only, also when it fails
$Encoding = $null
try { $Encoding = [Console]::OutputEncoding } catch { }
$Tls = [Net.ServicePointManager]::SecurityProtocol

try {
    try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch { }
    [Net.ServicePointManager]::SecurityProtocol = $Tls -bor [Net.SecurityProtocolType]::Tls12

    switch ($env:PROCESSOR_ARCHITECTURE) {
        'AMD64' { $UvTarget = 'x86_64-pc-windows-msvc'; $UvSha256 = '75d05de6762778c31ee183398de7dd15093fad0ed90b1f236d8205ea5ec00c90' }
        'ARM64' { $UvTarget = 'aarch64-pc-windows-msvc'; $UvSha256 = '13294e232ececbe709c06b74e6ced06f2a225ea5591476685362f22be56a50d5' }
        default { throw ((Msg '\u041f\u0440\u043e\u0446\u0435\u0441\u0441\u043e\u0440 {0} \u043d\u0435 \u043f\u043e\u0434\u0434\u0435\u0440\u0436\u0438\u0432\u0430\u0435\u0442\u0441\u044f') -f $env:PROCESSOR_ARCHITECTURE) }
    }

    $Data = Join-Path $env:LOCALAPPDATA 'drehmal-ru'
    $Cache = Join-Path $Data 'cache'

    # uv goes into a folder of its own that appears only once it is complete
    $UvDir = Join-Path $Data "uv\$UvVersion"
    $Uv = Join-Path $UvDir 'uv.exe'
    if (-not (Test-Path $Uv)) {
        Write-Host ((Msg '\u0421\u043a\u0430\u0447\u0438\u0432\u0430\u044e uv {0}') -f $UvVersion)
        $archive = Join-Path $Cache "uv-$UvVersion-$UvTarget.$PID.zip"
        Get-Checked "https://github.com/astral-sh/uv/releases/download/$UvVersion/uv-$UvTarget.zip" $archive $UvSha256
        $part = "$UvDir.$PID.part"
        if (Test-Path $part) { Remove-Item -Recurse -Force $part }
        Expand-Archive -Force -Path $archive -DestinationPath $part
        Remove-Item $archive -Force
        if (-not (Test-Path (Join-Path $part 'uv.exe'))) { Remove-Item -Recurse -Force $part; throw ((Msg '\u0410\u0440\u0445\u0438\u0432 uv {0} \u0440\u0430\u0441\u043f\u0430\u043a\u043e\u0432\u0430\u043d \u043d\u0435 \u043f\u043e\u043b\u043d\u043e\u0441\u0442\u044c\u044e') -f $UvVersion) }
        # a folder is only ever moved into place whole, never removed: when another run got there
        # first, Move-Item puts this copy inside it, and it is dropped
        if (-not (Test-Path $UvDir)) { try { Move-Item $part $UvDir -ErrorAction Stop } catch { } }
        foreach ($p in @($part, (Join-Path $UvDir (Split-Path $part -Leaf)))) {
            if (Test-Path $p) { Remove-Item -Recurse -Force $p }
        }
        if (-not (Test-Path $Uv)) { throw ((Msg '\u0412 {0} \u043d\u0435\u0442 uv: \u0443\u0434\u0430\u043b\u0438\u0442\u0435 \u044d\u0442\u0443 \u043f\u0430\u043f\u043a\u0443 \u0438 \u0437\u0430\u043f\u0443\u0441\u0442\u0438\u0442\u0435 \u0441\u043d\u043e\u0432\u0430') -f $UvDir) }
    }

    $Wheel = Join-Path $Cache "wheels\$WheelSha256\drehmal_ru-$Version-py3-none-any.whl"  # by hash: release candidates share a version
    # DREHMAL_RU_WHEEL_URL: another address of the same wheel (a mirror, file:// for a rehearsal);
    # the hash still applies
    $WheelUrl = if ($env:DREHMAL_RU_WHEEL_URL) { $env:DREHMAL_RU_WHEEL_URL } else {
        "https://github.com/$Repo/releases/download/$Tag/drehmal_ru-$Version-py3-none-any.whl" }
    Write-Host ((Msg '\u0421\u043a\u0430\u0447\u0438\u0432\u0430\u044e drehmal-ru {0}') -f $Version)
    Get-Checked $WheelUrl $Wheel $WheelSha256

    $extra = @()
    if ($env:DREHMAL_RU_ARGS) {
        # parsed like a command line ("x" stands in for the command name)
        $extra = @([System.Management.Automation.PSParser]::Tokenize("x $env:DREHMAL_RU_ARGS", [ref]$null) |
            Select-Object -Skip 1 |
            Where-Object { $_.Type -in 'CommandArgument', 'CommandParameter', 'String', 'Number' } |
            ForEach-Object { $_.Content })
    }
    $env:DREHMAL_RU_ARGS = $null
    $env:UV_PYTHON_INSTALL_DIR = Join-Path $Data 'python'
    $env:UV_TOOL_DIR = Join-Path $Data 'tools'
    $env:UV_CACHE_DIR = Join-Path $Cache 'uv'
    $env:UV_PYTHON_PREFERENCE = 'only-managed'
    $env:PYTHONUTF8 = '1'
    & $Uv tool run --python 3.14 --from $Wheel drehmal-ru @extra @args
} finally {
    foreach ($k in $Keep.Keys) { [Environment]::SetEnvironmentVariable($k, $Keep[$k]) }
    if ($Encoding) { try { [Console]::OutputEncoding = $Encoding } catch { } }
    [Net.ServicePointManager]::SecurityProtocol = $Tls
}
} @args
# run as a file (CI, the .cmd): pass the exit code on; under `irm | iex` an exit would close the window
if ($PSCommandPath) { exit $LASTEXITCODE }
