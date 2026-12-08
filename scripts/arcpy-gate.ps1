<#
.SYNOPSIS
    Runs the kapipy arcpy gate: the test suite, excluding live tests, in the
    ArcGIS Pro clone env.

.DESCRIPTION
    CI cannot install arcpy, so this local run must pass before each release
    and in any PR that touches an arcpy path. It runs
    `python -m pytest -m "not live"` (arcpy-marked tests included) against the
    source in this checkout, then prints a summary block to paste into the PR.

    The checkout's `src` folder is put first on PYTHONPATH, so the gate tests
    this checkout even when the env holds an editable install of another one.
    The script never installs anything.

    Exit code: 0 when the gate passes, pytest's exit code when tests fail,
    and 2 when the env is not usable.

.PARAMETER EnvPath
    The conda env to run in. Defaults to the ArcGIS Pro clone at
    %LOCALAPPDATA%\ESRI\conda\envs\arcgispro-py3-clone.

.PARAMETER PytestArgs
    Extra arguments passed to pytest after the gate's own, for example
    `-x` or a test path.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\arcpy-gate.ps1

.EXAMPLE
    .\scripts\arcpy-gate.ps1 -EnvPath "D:\envs\arcgispro-py3-clone" -PytestArgs -x
#>
[CmdletBinding()]
param(
    [string]$EnvPath = (Join-Path $env:LOCALAPPDATA "ESRI\conda\envs\arcgispro-py3-clone"),
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PytestArgs = @()
)

$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$srcDir = Join-Path $repoRoot "src"
$python = Join-Path $EnvPath "python.exe"

function Stop-Gate([string]$message) {
    Write-Host "arcpy gate: $message" -ForegroundColor Red
    exit 2
}

if (-not (Test-Path $python)) {
    Stop-Gate "no python.exe in '$EnvPath'. Pass -EnvPath with the path to your ArcGIS Pro clone env."
}

# Test this checkout's source, not whatever the env's editable install points at.
$savedPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$srcDir;$env:PYTHONPATH" } else { $srcDir }
$probeFile = Join-Path ([IO.Path]::GetTempPath()) ("kapipy-arcpy-gate-probe-{0}.py" -f [guid]::NewGuid())
Push-Location $repoRoot
try {
    # Preflight: the modules the gate needs, plus the versions for the summary.
    $probe = @'
import importlib, json, platform, sys
out = {"python": platform.python_version(), "missing": []}
for name in ("arcpy", "arcgis", "pandas", "pytest", "respx", "dotenv"):
    try:
        importlib.import_module(name)
    except Exception as exc:
        out["missing"].append(f"{name} ({type(exc).__name__}: {exc})")
try:
    import kapipy
    out["kapipy_path"] = kapipy.__file__
    # The checkout's version, not the env's install metadata, which may be stale.
    import tomllib
    with open("pyproject.toml", "rb") as f:
        out["kapipy"] = tomllib.load(f)["project"]["version"]
    if kapipy.__version__ != out["kapipy"]:
        out["kapipy"] += f" (env metadata says {kapipy.__version__})"
except Exception as exc:
    out["missing"].append(f"kapipy ({type(exc).__name__}: {exc})")
for name in ("arcgis", "pandas", "pytest"):
    if name in sys.modules:
        out[name] = sys.modules[name].__version__
if "arcpy" in sys.modules:
    info = sys.modules["arcpy"].GetInstallInfo()
    out["arcpy"] = info.get("Version", "?")
    out["arcpy_product"] = info.get("ProductName", "?")
print("GATE-PROBE " + json.dumps(out))
'@
    # A file, not -c: Windows PowerShell 5.1 mangles quotes in native arguments.
    Set-Content -Path $probeFile -Value $probe -Encoding ASCII
    $probeLine = & $python $probeFile | Where-Object { "$_" -like "GATE-PROBE *" } | Select-Object -Last 1
    if (-not $probeLine) {
        Stop-Gate "could not run Python in '$EnvPath'."
    }
    $info = ("$probeLine".Substring(11)) | ConvertFrom-Json

    if ($info.missing.Count -gt 0) {
        Write-Host "arcpy gate: the env is missing modules the test suite needs:" -ForegroundColor Red
        $info.missing | ForEach-Object { Write-Host "  - $_" -ForegroundColor Red }
        Write-Host "Install the test dependencies into the clone (never into arcgispro-py3 itself), for example:"
        Write-Host "  `"$python`" -m pip install pytest respx python-dotenv"
        exit 2
    }

    $expected = Join-Path $srcDir "kapipy"
    if (-not ([IO.Path]::GetFullPath($info.kapipy_path)).StartsWith([IO.Path]::GetFullPath($expected), [StringComparison]::OrdinalIgnoreCase)) {
        Stop-Gate "kapipy was imported from '$($info.kapipy_path)', not from this checkout ('$expected')."
    }

    # How many arcpy-marked tests the run includes, so a gate that ran none is visible.
    $collected = & $python -m pytest -m "arcpy and not live" --collect-only -q -p no:cacheprovider | Out-String
    $arcpyCount = 0
    if ($collected -match "(\d+)(?:/\d+)? tests? collected") { $arcpyCount = [int]$Matches[1] }
    elseif ($collected -match "(\d+) selected") { $arcpyCount = [int]$Matches[1] }

    # The gate run itself. Output streams to the console; JUnit XML gives the counts.
    $junit = Join-Path ([IO.Path]::GetTempPath()) ("kapipy-arcpy-gate-{0}.xml" -f [guid]::NewGuid())
    $gateArgs = @("-m", "pytest", "-m", "not live", "--junitxml=$junit") + $PytestArgs
    $started = Get-Date
    & $python @gateArgs
    $exitCode = $LASTEXITCODE
    $elapsed = (Get-Date) - $started

    $counts = @{ tests = 0; failures = 0; errors = 0; skipped = 0 }
    if (Test-Path $junit) {
        [xml]$report = Get-Content -Raw $junit
        foreach ($suite in $report.SelectNodes("//testsuite")) {
            foreach ($key in @("tests", "failures", "errors", "skipped")) {
                $counts[$key] += [int]$suite.GetAttribute($key)
            }
        }
        Remove-Item $junit -ErrorAction SilentlyContinue
    }
    $passed = $counts.tests - $counts.failures - $counts.errors - $counts.skipped

    $commit = (git -C $repoRoot rev-parse --short HEAD 2>$null)
    $branch = (git -C $repoRoot rev-parse --abbrev-ref HEAD 2>$null)
    $dirty = if (git -C $repoRoot status --porcelain 2>$null) { " (uncommitted changes)" } else { "" }
    $result = if ($exitCode -eq 0) { "PASS" } else { "FAIL (pytest exit code $exitCode)" }

    $summary = @"
### arcpy gate: $result

``````text
Result         : $result
Tests          : $passed passed, $($counts.failures) failed, $($counts.errors) errors, $($counts.skipped) skipped ($($counts.tests) total)
arcpy tests    : $arcpyCount collected (marker 'arcpy')
Duration       : $([math]::Round($elapsed.TotalSeconds, 1)) s
Run at         : $((Get-Date).ToString("yyyy-MM-dd HH:mm zzz"))
Commit         : $commit on $branch$dirty
Command        : $((@('python -m pytest -m "not live"') + $PytestArgs) -join ' ')
Env            : $(Split-Path -Leaf $EnvPath)
Python         : $($info.python)
kapipy         : $($info.kapipy) (source: this checkout)
arcgis         : $($info.arcgis)
arcpy          : $($info.arcpy) ($($info.arcpy_product))
pandas         : $($info.pandas)
pytest         : $($info.pytest)
``````
"@

    Write-Host ""
    Write-Host "---- paste into the PR description ----"
    Write-Host $summary
    Write-Host "---------------------------------------"
    exit $exitCode
}
finally {
    Pop-Location
    $env:PYTHONPATH = $savedPythonPath
    Remove-Item $probeFile -ErrorAction SilentlyContinue
}
