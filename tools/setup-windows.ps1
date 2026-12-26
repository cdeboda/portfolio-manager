# Sets up the bundled Python for Portfolio Rebalancer after downloading the app from GitHub.
# Run it with "Setup.bat" in the main folder (double-click). It needs internet and takes a few minutes.
# It makes the same python\ folder as the full Windows zip: Python 3.13 from NuGet plus the exact
# libraries in tools\requirements-windows.txt. Nothing is installed on the PC itself.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'   # much faster downloads
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$PyVersion = '3.13.17'                      # keep in step with PY_VERSION in tools/build.sh
$Root = Split-Path -Parent $PSScriptRoot
$Py = Join-Path $Root 'python'
$Tmp = Join-Path $env:TEMP ("pr-setup-" + [guid]::NewGuid().ToString('N'))

if (-not [Environment]::Is64BitOperatingSystem) { throw 'Portfolio Rebalancer needs 64-bit Windows.' }
if (Test-Path (Join-Path $Py 'python.exe')) {
    Write-Host 'The python folder is already set up. Delete it first to set it up again.'
    exit 0
}

# Ignore any other Python setup on this PC, so every library lands in python\ (the app ignores the rest too)
$env:PYTHONNOUSERSITE = '1'; $env:PYTHONHOME = ''; $env:PYTHONPATH = ''; $env:PIP_USER = '0'
$CreatedPy = $false

try {
    New-Item -ItemType Directory -Path $Tmp | Out-Null
    Write-Host "Downloading Python $PyVersion..."
    $Zip = Join-Path $Tmp 'python.zip'
    Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/python/$PyVersion/python.$PyVersion.nupkg" -OutFile $Zip -UseBasicParsing
    Expand-Archive $Zip (Join-Path $Tmp 'pkg')
    Move-Item (Join-Path $Tmp 'pkg\tools') $Py
    $CreatedPy = $true
    Remove-Item (Join-Path $Py 'include'), (Join-Path $Py 'libs') -Recurse -Force -ErrorAction SilentlyContinue

    Write-Host 'Installing the libraries (this is the slow part)...'
    & (Join-Path $Py 'python.exe') -m pip install --quiet --disable-pip-version-check --no-warn-script-location `
        --no-deps --only-binary=:all: -r (Join-Path $PSScriptRoot 'requirements-windows.txt')
    if ($LASTEXITCODE -ne 0) { throw 'Installing the libraries failed.' }

    Write-Host 'Tidying up...'
    $SP = Join-Path $Py 'Lib\site-packages'
    # Same trimming as the full zip: pip and its installer, Jupyter add-ons, C++ sources, test suites
    Get-ChildItem $SP -Directory -Filter 'pip*' | Where-Object { $_.Name -eq 'pip' -or $_.Name -like 'pip-*.dist-info' } | Remove-Item -Recurse -Force
    foreach ($d in @('share', 'etc', 'bin', 'pyarrow\include', 'pyarrow\src')) {
        Remove-Item (Join-Path $SP $d) -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-Item (Join-Path $Py 'Lib\ensurepip') -Recurse -Force -ErrorAction SilentlyContinue
    Remove-Item (Join-Path $Py 'Scripts') -Recurse -Force -ErrorAction SilentlyContinue  # pip's launchers hold this PC's path
    foreach ($lib in @('numpy', 'pandas', 'pyarrow')) {
        Get-ChildItem (Join-Path $SP $lib) -Directory -Recurse -Filter 'tests' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    }
    # pyarrow's network (Flight), cloud storage (S3) and query (Substrait) parts and its own tests, plus Pillow's AVIF
    # support: nothing else links to them and their imports are guarded. Missing files are fine.
    foreach ($g in @('pyarrow\arrow_flight.dll', 'pyarrow\arrow_python_flight.dll', 'pyarrow\_flight.*.pyd',
                     'pyarrow\arrow_substrait.dll', 'pyarrow\_substrait.*.pyd', 'pyarrow\arrow_s3.dll', 'pyarrow\_s3fs.*.pyd',
                     'pyarrow\_pyarrow_cpp_tests.*.pyd', 'pyarrow\conftest.py', 'pyarrow\includes', 'PIL\_avif.*.pyd')) {
        Remove-Item (Join-Path $SP $g) -Recurse -Force -ErrorAction SilentlyContinue
    }
    # Files only used to compile or type-check the libraries (license files and dist-info stay)
    Get-ChildItem $SP -Recurse -File -Include '*.lib', '*.h', '*.hpp', '*.pxi', '*.pxd', '*.pyx', '*.pyi' -ErrorAction SilentlyContinue |
        Where-Object { $_.FullName -notmatch '\.dist-info\\' } | Remove-Item -Force -ErrorAction SilentlyContinue
    Get-ChildItem $Py -Directory -Recurse -Filter '__pycache__' | Remove-Item -Recurse -Force

    Write-Host 'Precompiling so the app starts fast...'
    & (Join-Path $Py 'python.exe') -m compileall -q -j 0 --invalidation-mode unchecked-hash -s $Root (Join-Path $Py 'Lib') | Out-Null  # -s: no PC path or username inside

    New-Item -ItemType Directory -Path (Join-Path $Root 'data') -Force | Out-Null
    Write-Host ''
    Write-Host 'Done. Start the app with "Portfolio Rebalancer.bat".'
}
catch {
    Write-Host ''
    Write-Host "Setup failed: $($_.Exception.Message)" -ForegroundColor Red
    if ($CreatedPy) { Remove-Item $Py -Recurse -Force -ErrorAction SilentlyContinue }  # no half-made python folder
    Write-Host 'Nothing outside this folder was changed. Check your internet connection and run Setup.bat again.'
    exit 1
}
finally {
    Remove-Item $Tmp -Recurse -Force -ErrorAction SilentlyContinue
}
