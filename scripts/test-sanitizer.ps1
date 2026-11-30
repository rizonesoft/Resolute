<#
.SYNOPSIS
    Configure, build, and run the Catch2 test suite under ASan + fatal UBSan.

.DESCRIPTION
    Standalone sanitizer check outside scripts/check-all.ps1's default path
    (Conclave-SDK D00 T03 s14). Uses the `sanitizer` CMake preset (RelWithDebInfo,
    build/sanitizer) so neither Bin/Release nor Bin/Debug is touched.
    After Resolute-SDK D00 T01 s3 moved the 113 UI library and harness cases to
    Resolute-SDK, this script covers Resolute's remaining 34 default launcher and
    deferred cases; Resolute-SDK D00 T01 s11 restores ASan coverage over the moved
    SDK suite through the SDK's own `asan` preset.
#>

[CmdletBinding()]
param(
    [switch]$Clean
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$Cmake = Join-Path $RepoRoot 'sdk\reskit\cmake\bin\cmake.exe'
$Ctest = Join-Path $RepoRoot 'sdk\reskit\cmake\bin\ctest.exe'
$LlvmBin = Join-Path $RepoRoot 'sdk\reskit\llvm-mingw\bin'

foreach ($req in @($Cmake, $Ctest, (Join-Path $LlvmBin 'clang++.exe'))) {
    if (-not (Test-Path $req)) {
        Write-Error "test-sanitizer: missing pinned tool '$req'. Run: pwsh scripts/bootstrap.ps1"
        exit 1
    }
}

$BuildDir = Join-Path $RepoRoot 'build\sanitizer'
if ($Clean -and (Test-Path $BuildDir)) {
    Remove-Item -Recurse -Force $BuildDir
}

$origPath = $env:PATH
$env:PATH = "$LlvmBin;$origPath"
Push-Location $RepoRoot
try {
    Write-Host "test-sanitizer: configuring preset 'sanitizer'..."
    & $Cmake --preset sanitizer
    if ($LASTEXITCODE -ne 0) {
        Write-Host "test-sanitizer: FAILED at stage 'configure' (exit $LASTEXITCODE)"
        exit $LASTEXITCODE
    }

    Write-Host "test-sanitizer: building resolute_tests under preset 'sanitizer'..."
    & $Cmake --build --preset sanitizer --target resolute_tests
    if ($LASTEXITCODE -ne 0) {
        Write-Host "test-sanitizer: FAILED at stage 'build' (exit $LASTEXITCODE)"
        exit $LASTEXITCODE
    }

    Write-Host "test-sanitizer: running ctest --preset sanitizer..."
    & $Ctest --preset sanitizer --output-on-failure
    if ($LASTEXITCODE -ne 0) {
        Write-Host "test-sanitizer: FAILED at stage 'ctest' (exit $LASTEXITCODE)"
        exit $LASTEXITCODE
    }

    Write-Host "test-sanitizer: ok"
    exit 0
}
finally {
    Pop-Location
    $env:PATH = $origPath
}
