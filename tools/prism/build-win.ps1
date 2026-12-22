# Build prism.dll (x64) from the pinned Prism source and copy it, with its
# license texts, into packaging\, where BlindPilot.spec picks it up.
# Re-runnable: a previous clone/build tree is reused, the pin still wins.
param([string]$Source = '', [string]$Build = '')
$ErrorActionPreference = 'Stop'
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = (Resolve-Path (Join-Path $Here '..\..')).Path
$Packaging = Join-Path $Root 'packaging'
$Pin = '4f5d359a887c7e67ac730685585450b37baf95c9'
$Scratch = if ($env:RUNNER_TEMP) { $env:RUNNER_TEMP } else { $env:TEMP }
if (-not $Source) { $Source = Join-Path $Scratch 'bp-prism-src' }
if (-not $Build) { $Build = Join-Path $Scratch 'bp-prism-build' }

if (-not (Test-Path (Join-Path $Source '.git'))) {
    git clone --depth 1 https://github.com/ethindp/prism $Source
    if ($LASTEXITCODE -ne 0) { throw 'git clone of Prism failed' }
}
git -C $Source fetch --depth 1 origin $Pin
if ($LASTEXITCODE -ne 0) { throw "git fetch of Prism pin $Pin failed" }
git -C $Source checkout --quiet $Pin
if ($LASTEXITCODE -ne 0) { throw "git checkout of Prism pin $Pin failed" }

cmake -S $Source -B $Build -G 'Visual Studio 17 2022' -A x64 `
    -DPRISM_ENABLE_TESTS=OFF -DPRISM_ENABLE_DEMOS=OFF -DBUILD_SHARED_LIBS=ON
if ($LASTEXITCODE -ne 0) { throw 'Prism cmake configure failed' }
cmake --build $Build --config Release -j 4
if ($LASTEXITCODE -ne 0) { throw 'Prism build failed' }

$Dll = Join-Path $Build 'Release\prism.dll'
if (-not (Test-Path $Dll)) { throw "Prism build reported success but $Dll was not created" }
Copy-Item $Dll (Join-Path $Packaging 'prism.dll') -Force
Copy-Item (Join-Path $Source 'LICENSES') (Join-Path $Packaging 'prism-licenses') -Recurse -Force
Write-Output "Built $Packaging\prism.dll"
