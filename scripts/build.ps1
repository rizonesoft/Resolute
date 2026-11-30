<#
.SYNOPSIS
    Build any tool in the suite, or all of them.

.DESCRIPTION
    The one build command. Replaces reskit/Build-Resolute.ps1,
    reskit/Build-Extension.ps1 and reskit/Build-All.ps1, which D00 T01 §4
    removed: three near-identical scripts is the fourteen-copies failure
    AGENTS.md exists to prevent, arriving one script at a time. One of the
    three was also silently broken, deciding whether to build the launcher by
    testing for a `shell/` directory that does not exist.

    TARGETS
      Resolute      the launcher, built from the root through its CMake preset
      <Extension>   any directory under extensions/ holding a CMakeLists.txt,
                    built STANDALONE the way it ships, with its own project()
                    call and without the root ever being read

    The standalone extension path is deliberate and is not an implementation
    detail. D00 T01 §2 shipped a defect that only appeared there: flags set at
    the root never reach an extension its own script configures directly, and
    the independent review found it by building RegStudio that way. A build
    command that only ever built extensions through the root would not be able
    to see that class of defect at all.

    OUTPUT, one documented place
      Bin\<Config>\Resolute.exe          the launcher
      Bin\<Config>\System\<Tool>.exe     every extension
    where <Config> is Debug or Release. Nothing is written outside the
    repository or the SDK it pins and no absolute path is baked into any build file: the AutoIt
    suite under resolute_au3/ no longer builds because 13 .sni descriptors
    point at R:\Workspace\Resolute, which stopped existing.

    ARCHITECTURE
      x86-64 only. D00 T01 §1 recorded that as a dated default: ARM64 is out of
      scope until there is a machine to drive a test on, and i686 is outside
      the Windows 10 1809 floor's practical audience.

.PARAMETER Name
    The tool to build. Omit with -All.

.PARAMETER All
    Build the launcher and every extension.

.PARAMETER ResetMovedTrees
    Remove the build trees a clone at another path made, and build nothing.

.PARAMETER Config
    Debug or Release. Defaults to Release.

.EXAMPLE
    pwsh scripts/build.ps1 Resolute
    pwsh scripts/build.ps1 RegStudio -Config Debug
    pwsh scripts/build.ps1 -All
#>

[CmdletBinding(DefaultParameterSetName = 'One')]
param(
    [Parameter(ParameterSetName = 'One', Position = 0, Mandatory = $true)]
    [string]$Name,

    [Parameter(ParameterSetName = 'All', Mandatory = $true)]
    [switch]$All,

    [Parameter(ParameterSetName = 'Reset', Mandatory = $true)]
    [switch]$ResetMovedTrees,

    [ValidateSet('Debug', 'Release')]
    [string]$Config = 'Release'
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$RepoRoot = Split-Path $PSScriptRoot -Parent

# CMake reads a backslash as an escape in the cache files it writes, so any
# tool path handed to it must use forward slashes. D00 T01 §2 learned this when
# CMakeRCCompiler.cmake failed to parse.
$RepoRootFwd = $RepoRoot -replace '\\', '/'

$Cmake = Join-Path $RepoRoot 'sdk\reskit\cmake\bin\cmake.exe'
$Ninja = Join-Path $RepoRoot 'sdk\reskit\ninja\ninja.exe'
$Python = Join-Path $RepoRoot 'sdk\reskit\python\python.exe'
$Sccache = Join-Path $RepoRoot 'sdk\reskit\sccache\sccache.exe'

# The compile cache lives under build/, capped, never in the user profile:
# a cache in the profile is machine state two checkouts would silently
# share, which is the system-wide coupling this toolchain exists to end.
# The CMake presets set the same variables for direct configure runs.
$env:SCCACHE_DIR = Join-Path $RepoRoot 'build\sccache'
$env:SCCACHE_CACHE_SIZE = '10G'

# ── The toolchain has to be there before anything is built ───
#
# Failing by name here rather than letting cmake fail somewhere downstream:
# D00 T01 §1 made the locator report what it looked for and what fixes it, and
# a build command that dies with "command not found" undoes that.
function Assert-Toolchain {
    $missing = @()
    if (-not (Test-Path $Cmake)) { $missing += 'sdk\reskit\cmake\bin\cmake.exe' }
    if (-not (Test-Path $Ninja)) { $missing += 'sdk\reskit\ninja\ninja.exe' }
    if (-not (Test-Path $Python)) { $missing += 'sdk\reskit\python\python.exe' }
    if (-not (Test-Path $Sccache)) { $missing += 'sdk\reskit\sccache\sccache.exe' }
    $clang = Join-Path $RepoRoot 'sdk\reskit\llvm-mingw\bin\clang++.exe'
    if (-not (Test-Path $clang)) { $missing += 'sdk\reskit\llvm-mingw\bin\clang++.exe' }

    if ($missing.Count -gt 0) {
        Write-Host 'build: the portable toolchain is not installed' -ForegroundColor Red
        foreach ($m in $missing) { Write-Host "  missing: $m" -ForegroundColor Red }
        Write-Host '  fix    : pwsh scripts/bootstrap.ps1' -ForegroundColor Yellow
        exit 1
    }
}

# ── What the project defines ─────────────────────────────────
#
# Discovered rather than listed, so a tool added under extensions/ is built by
# -All without this script being edited. A hardcoded list is how the AutoIt
# tree ended up with descriptors nobody maintained.
function Get-Extensions {
    $dir = Join-Path $RepoRoot 'extensions'
    if (-not (Test-Path $dir)) { return @() }
    return @(Get-ChildItem -Path $dir -Directory |
        Where-Object { Test-Path (Join-Path $_.FullName 'CMakeLists.txt') })
}

function Get-OutputDir {
    param([string]$Configuration)
    return (Join-Path $RepoRoot "Bin\$Configuration")
}

# ── Keep the diagnostics, bound the output ───────────────────
#
# Piping a failed compile to Out-Null throws away the one thing the reader
# needs: ninja prints the failing command and the compiler's diagnostics on
# stdout. The full log is kept under build/logs/, which is gitignored, and a
# bounded excerpt is printed on failure. That is AGENTS.md's output discipline
# rather than an exception to it, and the independent review found the script
# reporting "compile failed" with nothing a reader could act on.
$LogDir = Join-Path $RepoRoot 'build\logs'

function Invoke-Logged {
    param([string]$LogName, [scriptblock]$Command)

    New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
    $log = Join-Path $LogDir "$LogName.log"
    & $Command 2>&1 | Tee-Object -FilePath $log | Out-Null
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        Write-Host "  --- last 25 lines of $LogName.log ---" -ForegroundColor DarkYellow
        Get-Content $log -Tail 25 | ForEach-Object { Write-Host "  $_" -ForegroundColor DarkYellow }
        Write-Host "  --- full log: $log" -ForegroundColor DarkYellow
    }
    return $code
}

# ── A build tree made by a clone that has since moved ────────
#
# CMake writes the source directory into CMakeCache.txt and refuses to
# configure a tree whose cache names another one ("does not match the source
# ... used to generate cache"). A clone that is moved or renamed therefore
# cannot build until its build trees are deleted by hand, which an unattended
# run cannot know to do: on 2026-11-10 this clone had moved from
# D:\GitHub\Resolute and every configure failed on that line. Build trees are
# derived output, so those that belong to another location are removed here
# and rebuilt. A move makes every tree stale at once, and the fetched
# dependencies under build\deps carry the same absolute paths in their
# sub-builds and are shared by the trees, so all of it goes in one pass before
# anything is built: removing them one target at a time would pull the
# dependencies out from under a tree this run had just rebuilt.
function Get-MovedBuildTrees {
    $trees = @()
    foreach ($preset in 'debug', 'release') {
        $trees += [pscustomobject]@{ Dir = (Join-Path $RepoRoot "build\$preset"); Source = $RepoRoot }
    }
    foreach ($ext in Get-Extensions) {
        $extBuild = Join-Path $ext.FullName 'build'
        if (Test-Path $extBuild) {
            foreach ($d in Get-ChildItem -Path $extBuild -Directory) {
                $trees += [pscustomobject]@{ Dir = $d.FullName; Source = $ext.FullName }
            }
        }
    }
    $moved = @()
    foreach ($t in $trees) {
        $cache = Join-Path $t.Dir 'CMakeCache.txt'
        if (-not (Test-Path $cache)) { continue }
        $line = Select-String -Path $cache -Pattern '^CMAKE_HOME_DIRECTORY:INTERNAL=(.*)$' | Select-Object -First 1
        if (-not $line) { continue }
        $made = ($line.Matches[0].Groups[1].Value.Trim() -replace '/', '\').TrimEnd('\')
        if ($made -ine $t.Source.TrimEnd('\')) {
            $moved += [pscustomobject]@{ Dir = $t.Dir; MadeFor = $made }
            continue
        }
        # The same failure by another route: a tree whose cache names a compiler
        # that is no longer there. CMake refuses it ("is not a full path to an
        # existing compiler tool") and never recovers by itself. On 2026-11-15
        # the toolchain moved from reskit/ to sdk/reskit/ with the SDK, and
        # every tree made before that named the old path.
        # Every tool the cache names, not the compiler alone: a configure that
        # fails this way has already rewritten the compiler entries from the
        # preset, and leaves the archiver and the rest pointing at the old place.
        $tools = Select-String -Path $cache -Pattern '^CMAKE_(C_COMPILER|CXX_COMPILER|RC_COMPILER|AR|RANLIB|LINKER|MAKE_PROGRAM):[A-Z]+=(.+)$'
        foreach ($tool in $tools) {
            $path = $tool.Matches[0].Groups[2].Value.Trim()
            if ([IO.Path]::IsPathRooted($path) -and -not (Test-Path -LiteralPath $path)) {
                $moved += [pscustomobject]@{ Dir = $t.Dir; MadeFor = "the tool $path, which is gone" }
                break
            }
        }
    }
    return $moved
}

function Reset-MovedBuildTrees {
    $moved = @(Get-MovedBuildTrees)
    if ($moved.Count -eq 0) { return }
    foreach ($m in $moved) {
        Write-Host "build: $($m.Dir) was made for $($m.MadeFor); the tree is stale, so it is removed and rebuilt" -ForegroundColor Yellow
        Remove-Item -LiteralPath $m.Dir -Recurse -Force
    }
    $deps = Join-Path $RepoRoot 'build\deps'
    if (Test-Path $deps) {
        Write-Host "build: $deps is removed with them and fetched again" -ForegroundColor Yellow
        Remove-Item -LiteralPath $deps -Recurse -Force
    }
}

# ── The launcher ─────────────────────────────────────────────

function Build-Launcher {
    param([string]$Configuration)

    $preset = $Configuration.ToLowerInvariant()

    # `cmake --preset` looks for CMakePresets.json in the CURRENT directory, so
    # this has to run from the repository root or the launcher cannot be built
    # from anywhere else. Found by the independent review, which ran the script
    # from scripts/.
    Write-Host "  configuring Resolute ($Configuration)..." -ForegroundColor DarkGray
    Push-Location $RepoRoot
    try {
        $code = Invoke-Logged "Resolute-$Configuration-configure" { & $Cmake --preset $preset }
    }
    finally {
        Pop-Location
    }
    if ($code -ne 0) {
        Write-Host 'build: configure failed for Resolute' -ForegroundColor Red
        return $false
    }
    Capture-Db (Join-Path $RepoRoot "build\$preset\compile_commands.json")

    Write-Host "  compiling Resolute ($Configuration)..." -ForegroundColor DarkGray
    $code = Invoke-Logged "Resolute-$Configuration-build" { & $Cmake --build (Join-Path $RepoRoot "build\$preset") }
    if ($code -ne 0) {
        Write-Host 'build: compile failed for Resolute' -ForegroundColor Red
        return $false
    }

    # The root preset already sends the executable to Bin\<Config>, so there is
    # nothing to copy. Verified rather than assumed: a build command that
    # reports success without checking is what D00 T01 §1 and §2 each caught.
    $outDir = Get-OutputDir $Configuration
    $exe = Join-Path $outDir 'Resolute.exe'
    if (-not (Test-Path $exe)) {
        Write-Host "build: Resolute.exe not found at $exe after a successful compile" -ForegroundColor Red
        return $false
    }
    # Clean retired test helper moved to Resolute-SDK (D00 T01 s3) so an in-place
    # checkout upgrade does not leave an undeclared executable in Bin\<Config>.
    $retiredFlasher = Join-Path $outDir 'resolute_flasher.exe'
    if (Test-Path -LiteralPath $retiredFlasher) {
        Remove-Item -LiteralPath $retiredFlasher -Force
    }
    return $true
}

# ── An extension, built the way it ships ─────────────────────

function Build-Extension {
    param([string]$ExtName, [string]$Configuration)

    $extPath = Join-Path $RepoRoot "extensions\$ExtName"
    $buildDir = Join-Path $extPath "build\$Configuration"

    New-Item -ItemType Directory -Force -Path $buildDir | Out-Null

    Write-Host "  configuring $ExtName ($Configuration)..." -ForegroundColor DarkGray
    Push-Location $buildDir
    try {
        # --no-warn-unused-cli: an extension that declares only CXX leaves
        # CMAKE_C_COMPILER unused, and CMake says so on every configure. A
        # build command that prints a warning nobody can act on is a build
        # command whose output stops being read.
        $code = Invoke-Logged "$ExtName-$Configuration-configure" {
            & $Cmake "$extPath" -G Ninja --no-warn-unused-cli `
                "-DCMAKE_BUILD_TYPE=$Configuration" `
                "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON" `
                "-DCMAKE_C_COMPILER=$RepoRootFwd/sdk/reskit/llvm-mingw/bin/clang.exe" `
                "-DCMAKE_CXX_COMPILER=$RepoRootFwd/sdk/reskit/llvm-mingw/bin/clang++.exe" `
                "-DCMAKE_RC_COMPILER=$RepoRootFwd/sdk/reskit/llvm-mingw/bin/llvm-windres.exe" `
                "-DCMAKE_MAKE_PROGRAM=$RepoRootFwd/sdk/reskit/ninja/ninja.exe" `
                "-DCMAKE_C_COMPILER_LAUNCHER=$RepoRootFwd/sdk/reskit/sccache/sccache.exe" `
                "-DCMAKE_CXX_COMPILER_LAUNCHER=$RepoRootFwd/sdk/reskit/sccache/sccache.exe" `
                "-DFETCHCONTENT_BASE_DIR=$RepoRootFwd/build/deps/$Configuration" `
                "-DFETCHCONTENT_UPDATES_DISCONNECTED=ON"
        }
        if ($code -ne 0) {
            Write-Host "build: configure failed for $ExtName" -ForegroundColor Red
            return $false
        }
        Capture-Db (Join-Path $buildDir 'compile_commands.json')

        Write-Host "  compiling $ExtName ($Configuration)..." -ForegroundColor DarkGray
        $code = Invoke-Logged "$ExtName-$Configuration-build" { & $Cmake --build . }
        if ($code -ne 0) {
            Write-Host "build: compile failed for $ExtName" -ForegroundColor Red
            return $false
        }
    }
    finally {
        Pop-Location
    }

    # Search ONLY this configuration's own build tree. The previous version also
    # searched the extension's source-tree bin\ and took whichever executable
    # was newest, and the independent review showed what that costs: RegStudio
    # wrote every configuration to one path, so building Release, then Debug,
    # then Release again left the Debug binary in place, up to date as far as
    # ninja was concerned, and it was deployed as Release. The two files were
    # byte-identical.
    #
    # The extension now writes to its build tree (extensions/<T>/build/<Config>),
    # so scoping the search to that tree makes cross-configuration contamination
    # impossible rather than unlikely. Looking in a shared directory and sorting
    # by timestamp is a guess; looking in exactly one place is an answer.
    $built = Get-ChildItem -Path $buildDir -Filter '*.exe' -File -Recurse -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1

    if (-not $built) {
        Write-Host "build: no .exe found for $ExtName after a successful compile" -ForegroundColor Red
        return $false
    }

    # Deploy into the configuration that was actually built. The old script
    # hardcoded Bin\Release\System, so a Debug build landed in the Release tree.
    $systemDir = Join-Path (Get-OutputDir $Configuration) 'System'
    New-Item -ItemType Directory -Force -Path $systemDir | Out-Null
    Copy-Item $built.FullName -Destination $systemDir -Force
    return $true
}

# ── Dispatch ─────────────────────────────────────────────────

if ($ResetMovedTrees) {
    # Only the cleanup, without the toolchain or a build: what a clone that has just moved runs to see what goes.
    Reset-MovedBuildTrees
    exit 0
}

Assert-Toolchain
Reset-MovedBuildTrees

$extensions = Get-Extensions
$results = [ordered]@{}

if ($All) {
    $targets = @('Resolute') + @($extensions | ForEach-Object { $_.Name })
}
else {
    $known = @('Resolute') + @($extensions | ForEach-Object { $_.Name })
    $match = $known | Where-Object { $_ -ieq $Name } | Select-Object -First 1
    if (-not $match) {
        Write-Host "build: unknown tool '$Name'" -ForegroundColor Red
        Write-Host "  known targets: $($known -join ', ')" -ForegroundColor Yellow
        Write-Host '  or build everything with: pwsh scripts/build.ps1 -All' -ForegroundColor Yellow
        exit 2
    }
    $targets = @($match)
}

$script:DbExpect = @{}
function Capture-Db([string]$Path) {
    # Hash a compile database and its build.ninja the moment the configure produced them;
    # the build-record writer refuses if it changed through
    # compilation or publication (D07 T01 section 3).
    foreach ($f in @($Path, (Join-Path (Split-Path $Path) 'build.ninja'))) {
        if (Test-Path $f) {
            $rel = [IO.Path]::GetRelativePath($RepoRoot, $f) -replace '\\', '/'
            $script:DbExpect[$rel] = (Get-FileHash $f).Hash.ToLowerInvariant()
        }
    }
}

# Capture the input manifest BEFORE compiling: a source changed
# mid-build must not acquire build evidence (D07 T01 section 3).
$inputsBefore = (& $Python (Join-Path $RepoRoot 'scripts\tidy-ratchet.py') --print-input-manifest).Trim()
Write-Host "building $($targets.Count) target(s), $Config, x86-64" -ForegroundColor Cyan

foreach ($t in $targets) {
    if ($t -ieq 'Resolute') {
        $results[$t] = Build-Launcher -Configuration $Config
    }
    else {
        $results[$t] = Build-Extension -ExtName $t -Configuration $Config
    }
}

# ── Report every target and its result ───────────────────────

Write-Host ''
$failed = 0
foreach ($t in $results.Keys) {
    if ($results[$t]) {
        $where = if ($t -ieq 'Resolute') { "Bin\$Config\$t.exe" } else { "Bin\$Config\System\$t.exe" }
        Write-Host ("  {0,-16} OK      {1}" -f $t, $where) -ForegroundColor Green
    }
    else {
        Write-Host ("  {0,-16} FAILED" -f $t) -ForegroundColor Red
        $failed++
    }
}

Write-Host ''
if ($failed -gt 0) {
    Write-Host "build: $failed of $($results.Count) target(s) failed ($Config)" -ForegroundColor Red
    exit 1
}
Write-Host "build: $($results.Count) target(s) built, $Config, output under Bin\$Config\" -ForegroundColor Green
# Bind this successful build to its inputs and outputs: the ratchet
# refuses to certify artifacts its sources no longer match, and the
# conformance check's C24 consumes the chain (D07 T01 section 3).
if ($Config -eq 'Release') {
    & $Python (Join-Path $RepoRoot 'scripts\tidy-ratchet.py') --write-build-record (Join-Path $LogDir 'build-record.json') --build-config $Config --build-targets ($targets -join ',') --expect-inputs $inputsBefore --expect-dbs (($script:DbExpect.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" }) -join ';')
    if ($LASTEXITCODE -ne 0) { Write-Host 'build: writing the build record failed' -ForegroundColor Red; exit 1 }
}
exit 0
