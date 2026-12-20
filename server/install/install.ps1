# Installs the commontraces cli on Windows. In PowerShell:
#   irm __SITE__/install.ps1 | iex
#
# With uv, it installs commontraces as a uv tool. Without uv, it uses Python
# 3.9+ and installs one file, commontraces.py, plus a `commontraces` command.
# With neither, it installs uv first (https://docs.astral.sh/uv).
# Then it offers to log you in. $env:COMMONTRACES_NO_LOGIN = 1 skips that.
$ErrorActionPreference = 'Stop'
$Site = if ($env:COMMONTRACES_SITE) { $env:COMMONTRACES_SITE } else { '__SITE__' }
$Wheel = '__WHEEL__'
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

function Test-Python($exe, $pre) {
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $null }
    try {
        # The Store's placeholder python.exe fails here, and so does anything older than 3.9.
        $out = & $exe @pre -c "import sys; print(sys.executable if sys.version_info >= (3, 9) else '')" 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) { return ($out | Select-Object -Last 1).Trim() }
    } catch {}
    return $null
}

$Py = $null
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    foreach ($c in @(@{exe = 'py'; pre = @('-3')}, @{exe = 'python'; pre = @()}, @{exe = 'python3'; pre = @()})) {
        $Py = Test-Python $c.exe $c.pre
        if ($Py) { break }
    }
    if (-not $Py) {
        Write-Host "Python 3.9 or newer isn't installed, so this installs uv to run commontraces (https://docs.astral.sh/uv)."
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
        $UvBin = if ($env:XDG_BIN_HOME) { $env:XDG_BIN_HOME } else { Join-Path $HOME '.local\bin' }
        $env:Path = "$UvBin;$env:Path"
        if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
            throw "uv didn't install. Install Python 3.9+ or uv yourself, then run this again."
        }
    }
}

if (-not $Py) {
    Write-Host "Installing commontraces with uv..."
    uv tool install --force --quiet "$Site/dl/$Wheel"
    if ($LASTEXITCODE -ne 0) { throw "uv couldn't install commontraces" }
    $Bin = (uv tool dir --bin).Trim()
} else {
    Write-Host "Installing commontraces for $Py..."
    $Bin = Join-Path $env:LOCALAPPDATA 'commontraces'
    New-Item -ItemType Directory -Force -Path $Bin | Out-Null
    $Script = Join-Path $Bin 'commontraces.py'
    Invoke-WebRequest -UseBasicParsing -Uri "$Site/commontraces.py" -OutFile $Script
    # OEM is the code page cmd.exe reads .cmd files in, so a user folder with an accented name still works.
    Set-Content -Encoding OEM -Path (Join-Path $Bin 'commontraces.cmd') -Value "@`"$Py`" `"$Script`" %*"
}

$UserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not $UserPath) { $UserPath = '' }
if (-not (($UserPath -split ';') -contains $Bin)) {
    [Environment]::SetEnvironmentVariable('Path', (($UserPath.TrimEnd(';') + ';' + $Bin).TrimStart(';')), 'User')
    Write-Host "Added $Bin to your PATH. New terminals will find commontraces."
}
if (-not (($env:Path -split ';') -contains $Bin)) { $env:Path = "$Bin;$env:Path" }

# From here on, a message on stderr from commontraces isn't a reason to stop.
$ErrorActionPreference = 'Continue'
Write-Host "Installed $(commontraces --version)"
commontraces --site $Site whoami *> $null
if ($LASTEXITCODE -ne 0) {
    if (-not $env:COMMONTRACES_NO_LOGIN) {
        Write-Host ""
        commontraces --site $Site login
    }
    if ($env:COMMONTRACES_NO_LOGIN -or $LASTEXITCODE -ne 0) { Write-Host "Log in next:             commontraces login" }
}
Write-Host ""
Write-Host "Share a session:         commontraces"
Write-Host "Or let your agent do it: commontraces setup"
