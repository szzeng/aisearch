[CmdletBinding()]
param(
    [string]$Python = '',
    [string]$QwenModelDir = '',
    [string]$PlaceDatasetDir = '',
    [switch]$CleanBuild
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$pythonExe = if ($Python) { (Resolve-Path $Python).Path } else { Join-Path $root '.venv\Scripts\python.exe' }
$helper = Join-Path $root 'tools\packaging\release_windows.py'
$buildScript = Join-Path $root 'tools\packaging\build_onedir.py'
$smokeScript = Join-Path $root 'tools\diagnostics\packaged_api_smoke.py'
$releases = Join-Path $root 'releases'
$stage = $null
$stageCreatedByThisRun = $false
$cacheLock = $null
$buildCache = $null
$published = [Collections.Generic.List[string]]::new()
$totalTimer = [Diagnostics.Stopwatch]::StartNew()
$preflightTimer = [Diagnostics.Stopwatch]::StartNew()
Push-Location $root

function Invoke-Checked([string]$Executable, [string[]]$Arguments, [string]$Label) {
    & $Executable @Arguments
    $commandExit = $LASTEXITCODE
    & $pythonExe $helper preflight-exit --code $commandExit --phase $Label | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "$Label failed with exit code $commandExit" }
}

function Assert-OwnedStageDirectory([string]$Path, [string]$Parent) {
    $parentItem = Get-Item -LiteralPath $Parent -Force
    $targetItem = Get-Item -LiteralPath $Path -Force
    $reparsePoint = [IO.FileAttributes]::ReparsePoint
    if (($parentItem.Attributes -band $reparsePoint) -ne 0 -or ($targetItem.Attributes -band $reparsePoint) -ne 0) {
        throw 'Release staging directories must not be reparse points.'
    }
    $parentFull = [IO.Path]::GetFullPath($parentItem.FullName).TrimEnd('\') + '\'
    $targetFull = [IO.Path]::GetFullPath($targetItem.FullName)
    if (-not $targetFull.StartsWith($parentFull, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Release staging path resolved outside the releases directory.'
    }
}

try {
    if (-not [Environment]::Is64BitOperatingSystem) { throw 'Windows x64 is required.' }
    if (-not (Test-Path -LiteralPath $pythonExe -PathType Leaf)) { throw "Python 3.12.10 venv not found: $pythonExe" }
    $pythonVersion = (& $pythonExe -c 'import platform; print(platform.python_version())').Trim()
    if ($LASTEXITCODE -ne 0 -or $pythonVersion -ne '3.12.10') { throw "Expected Python 3.12.10, found '$pythonVersion'." }
    & $pythonExe -c 'import onnxruntime, PyInstaller; print("PyInstaller " + PyInstaller.__version__ + "; ONNX Runtime " + onnxruntime.__version__)' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Build dependencies are missing. Install the locked runtime and dev group with: uv sync --group dev --locked' }
    $uv = Get-Command uv -ErrorAction SilentlyContinue
    if (-not $uv) { throw 'uv is required but was not found on PATH.' }
    $uvVersion = (& $uv.Source --version).Trim()
    if ($LASTEXITCODE -ne 0) { throw "Could not read uv version: $uvVersion" }
    if (-not (Test-Path -LiteralPath (Join-Path $root 'uv.lock') -PathType Leaf)) { throw 'uv.lock is missing.' }
    Invoke-Checked $uv.Source @('lock', '--check', '--offline') 'uv lock --check'

    if (-not $PlaceDatasetDir) {
        $placePinPath = Join-Path $root 'tools\places\bundled-dataset-release.json'
        if (-not (Test-Path -LiteralPath $placePinPath -PathType Leaf)) { throw 'The pinned place dataset manifest is missing.' }
        try {
            $placePin = Get-Content -LiteralPath $placePinPath -Raw | ConvertFrom-Json
        } catch {
            throw "The pinned place dataset manifest is invalid: $_"
        }
        $datasetId = [string]$placePin.dataset_id
        if ($datasetId -notmatch '^[A-Za-z0-9][A-Za-z0-9._-]*$') { throw 'The pinned place dataset ID is invalid.' }
        $PlaceDatasetDir = Join-Path $root ("resources\place-datasets\$datasetId")
    }
    if (-not (Test-Path -LiteralPath $PlaceDatasetDir -PathType Container)) {
        throw "Place dataset directory not found: $PlaceDatasetDir"
    }
    $placeDataset = (Resolve-Path -LiteralPath $PlaceDatasetDir).Path

    $metadataText = & $pythonExe $helper metadata --root $root
    if ($LASTEXITCODE -ne 0) { throw 'Application version sources are inconsistent.' }
    $metadata = $metadataText | ConvertFrom-Json
    $version = [string]$metadata.version
    $sha = (& git -C $root rev-parse HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or $sha.Length -ne 40) { throw 'Could not determine the source Git SHA.' }
    $dirty = @(& git -C $root status --porcelain=v1 --untracked-files=all)
    if ($LASTEXITCODE -ne 0) { throw 'Could not inspect the Git worktree.' }
    if ($dirty.Count -gt 0) {
        $preview = ($dirty | Select-Object -First 12) -join [Environment]::NewLine
        throw "Release requires a clean committed worktree. Current changes:`n$preview"
    }

    $zipName = "PhotoSearch-v$version-win-x64.zip"
    $shaName = "$zipName.sha256"
    $reportName = "PhotoSearch-v$version-win-x64-report.json"
    $outputPaths = @($zipName, $shaName, $reportName) | ForEach-Object { Join-Path $releases $_ }
    Invoke-Checked $pythonExe (@($helper, 'preflight-output') + $outputPaths) 'release output preflight'

    $driveRoot = [IO.Path]::GetPathRoot($releases)
    $drive = Get-PSDrive -Name ([IO.Path]::GetPathRoot($driveRoot).TrimEnd('\').TrimEnd(':')) -ErrorAction SilentlyContinue
    if (-not $drive) { $drive = Get-PSDrive -Name (Split-Path -Qualifier $releases).TrimEnd(':') }
    $freeBytes = [long]$drive.Free
    $bundleEstimate = 11500000000L
    $zipEstimate = 6300000000L
    $knownBundle = Join-Path $root 'dist\PhotoSearch'
    if (Test-Path -LiteralPath $knownBundle -PathType Container) {
        $measured = (Get-ChildItem -LiteralPath $knownBundle -Recurse -File | Measure-Object -Property Length -Sum).Sum
        if ($measured -gt 0) { $bundleEstimate = [long]$measured }
        $zipEstimate = [long]($bundleEstimate * 0.56)
    }
    $requiredBytes = [long]([Math]::Ceiling($bundleEstimate * 1.75 + $zipEstimate + 1GB))
    try {
        Invoke-Checked $pythonExe @($helper, 'preflight-space', '--free', "$freeBytes", '--required', "$requiredBytes") 'disk space preflight'
    } catch {
        throw ("Insufficient disk space on {0}: available {1:N2} GiB, estimated need {2:N2} GiB. {3}" -f $drive.Name, ($freeBytes / 1GB), ($requiredBytes / 1GB), $_)
    }

    New-Item -ItemType Directory -Path $releases -Force | Out-Null
    $repoPrefix = [IO.Path]::GetFullPath($root).TrimEnd('\') + '\'
    $releasesItem = Get-Item -LiteralPath $releases -Force
    if (($releasesItem.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0 -or -not $releasesItem.FullName.StartsWith($repoPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'The releases output directory must be a regular directory inside the repository.'
    }
    $stage = Join-Path $releases ('.release-' + [Guid]::NewGuid().ToString('N'))
    $dist = Join-Path $stage 'dist'
    $bundle = Join-Path $dist 'PhotoSearch'
    $zipPart = Join-Path $stage ($zipName + '.part')
    New-Item -ItemType Directory -Path $stage | Out-Null
    $stageCreatedByThisRun = $true

    $cacheRoot = Join-Path $root 'build\release-cache'
    New-Item -ItemType Directory -Path $cacheRoot -Force | Out-Null
    try {
        $cacheLock = [IO.File]::Open((Join-Path $cacheRoot '.release.lock'), [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    } catch {
        throw 'Another Windows release process is using the PyInstaller cache.'
    }
    $cacheArguments = @($helper, 'prepare-cache', '--root', $root, '--cache-root', $cacheRoot)
    if ($CleanBuild) { $cacheArguments += '--clean' }
    $cacheText = & $pythonExe @cacheArguments
    if ($LASTEXITCODE -ne 0) { throw 'Could not prepare an isolated PyInstaller cache.' }
    $buildCache = $cacheText | ConvertFrom-Json
    $work = Join-Path ([string]$buildCache.path) 'work'
    $preflightTimer.Stop()

    $buildStarted = Get-Date
    $buildTimer = [Diagnostics.Stopwatch]::StartNew()
    Invoke-Checked $pythonExe @($buildScript, '--distpath', $dist, '--workpath', $work, '--place-dataset', $placeDataset) 'PyInstaller build'
    $buildTimer.Stop()
    $bundleTimer = [Diagnostics.Stopwatch]::StartNew()
    Invoke-Checked $pythonExe @($helper, 'validate-bundle', '--bundle', $bundle, '--run-ffmpeg-versions') 'onedir validation'
    $bundleTimer.Stop()

    $smokeWork = Join-Path $stage 'smoke-work'
    $smokeOutput = Join-Path $stage 'packaged-smoke.json'
    $smokeTimer = [Diagnostics.Stopwatch]::StartNew()
    $previousErrorPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        & $pythonExe $smokeScript --bundle $bundle --in-place --work-dir $smokeWork --output $smokeOutput
        $smokeExit = $LASTEXITCODE
    } finally { $ErrorActionPreference = $previousErrorPreference }
    $smokeTimer.Stop()
    $smoke = $null
    if ($smokeExit -eq 0) {
        try { $smoke = Get-Content -LiteralPath $smokeOutput -Raw | ConvertFrom-Json } catch { $smoke = $null }
    }
    if ($smokeExit -ne 0 -or -not $smoke -or $smoke.status -ne 'ok' -or $smoke.checks.in_place_frozen_run -ne $true) {
        try {
            & $pythonExe $helper smoke-failure --report $smokeOutput --releases $releases --version $version --sha $sha --code $smokeExit
            if ($LASTEXITCODE -ne 0) { Write-Warning 'Could not save smoke failure diagnostics.' }
        } catch { Write-Warning 'Could not save smoke failure diagnostics.' }
        throw "packaged API smoke failed with exit code $smokeExit"
    }

    $gpuSummary = $null
    $gpuValidation = 'GPU_NOT_TESTED'
    if ($QwenModelDir) {
        if (-not (Test-Path -LiteralPath $QwenModelDir -PathType Container)) { throw 'The explicitly supplied Qwen model directory does not exist.' }
        $gpuOutput = Join-Path $stage 'qwen-gpu-smoke.json'
        $manifest = Join-Path $bundle '_internal\tools\prepare_models\manifests\qwen3-vl-embedding-2b-exif-v2.json'
        $executable = Join-Path $bundle 'PhotoSearch.exe'
        $oldHubOffline = $env:HF_HUB_OFFLINE
        $oldTransformersOffline = $env:TRANSFORMERS_OFFLINE
        $oldTemp = $env:TEMP
        $oldTmp = $env:TMP
        try {
            $env:HF_HUB_OFFLINE = '1'
            $env:TRANSFORMERS_OFFLINE = '1'
            $env:TEMP = $smokeWork
            $env:TMP = $smokeWork
            Invoke-Checked $executable @('demo-search', '--manifest', $manifest, '--model-dir', $QwenModelDir, '--device', 'cuda', '--device-policy', 'gpu_required', '--output', $gpuOutput) 'frozen Qwen CUDA smoke'
        } finally {
            $env:HF_HUB_OFFLINE = $oldHubOffline
            $env:TRANSFORMERS_OFFLINE = $oldTransformersOffline
            $env:TEMP = $oldTemp
            $env:TMP = $oldTmp
        }
        $gpuSummaryText = & $pythonExe $helper gpu-summary --path $gpuOutput
        if ($LASTEXITCODE -ne 0) { throw 'Frozen Qwen GPU report did not meet required CUDA checks.' }
        $gpuSummary = $gpuSummaryText | ConvertFrom-Json
        $gpuValidation = 'GPU_VERIFIED'
    }

    $archiveTimer = [Diagnostics.Stopwatch]::StartNew()
    $archiveJson = & $pythonExe $helper archive --bundle $bundle --part $zipPart
    if ($LASTEXITCODE -ne 0) { throw 'ZIP creation or integrity verification failed.' }
    $archiveTimer.Stop()
    $archive = $archiveJson | ConvertFrom-Json
    $hashText = "$($archive.sha256) *$zipName`n"
    $report = [ordered]@{
        status = if ($gpuValidation -eq 'GPU_VERIFIED') { 'LOCAL_PACKAGE_PASS_GPU_VERIFIED' } else { 'LOCAL_PACKAGE_PASS_GPU_NOT_TESTED' }
        version = $version
        git_sha = $sha
        python_version = $pythonVersion
        uv_version = $uvVersion
        built_at_utc = $buildStarted.ToUniversalTime().ToString('o')
        build_exit_code = 0
        build_seconds = [Math]::Round($buildTimer.Elapsed.TotalSeconds, 1)
        preflight_seconds = [Math]::Round($preflightTimer.Elapsed.TotalSeconds, 1)
        pyinstaller_seconds = [Math]::Round($buildTimer.Elapsed.TotalSeconds, 1)
        bundle_validation_seconds = [Math]::Round($bundleTimer.Elapsed.TotalSeconds, 1)
        packaged_smoke_seconds = [Math]::Round($smokeTimer.Elapsed.TotalSeconds, 1)
        archive_seconds = [Math]::Round($archiveTimer.Elapsed.TotalSeconds, 1)
        total_seconds = [Math]::Round($totalTimer.Elapsed.TotalSeconds, 1)
        clean_build = [bool]$CleanBuild
        build_cache_identity = [string]$buildCache.identity
        build_cache_reused = [bool]$buildCache.cache_reused
        packaged_smoke = 'PASS'
        packaged_smoke_exit_code = 0
        gpu_validation = $gpuValidation
        gpu_smoke = $gpuSummary
        limitations = if ($gpuValidation -eq 'GPU_VERIFIED') { @('One local RTX/CUDA smoke only; no second clean Windows PC was tested.') } else { @('GPU not tested; package launchability is not a Qwen GPU compatibility claim.', 'No second clean Windows PC was tested.') }
        zip = $zipName
        zip_bytes = [long]$archive.zip_bytes
        sha256 = [string]$archive.sha256
        entries = [int]$archive.entries
        bundle_inventory = $archive.bundle_inventory
        place_dataset = $archive.place_dataset
        suitable_for_sharing = $false
    }
    $reportPart = Join-Path $stage $reportName
    $shaPart = Join-Path $stage $shaName
    [IO.File]::WriteAllText($reportPart, (($report | ConvertTo-Json -Depth 8) + "`n"), [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText($shaPart, $hashText, [Text.UTF8Encoding]::new($false))
    $zipOutput = Join-Path $releases $zipName
    $shaOutput = Join-Path $releases $shaName
    $reportOutput = Join-Path $releases $reportName
    [IO.File]::Move($shaPart, $shaOutput)
    $published.Add($shaOutput)
    [IO.File]::Move($reportPart, $reportOutput)
    $published.Add($reportOutput)
    [IO.File]::Move($zipPart, $zipOutput)
    $published.Add($zipOutput)
    Write-Host "Version: $version"
    Write-Host "Git SHA: $sha"
    Write-Host "ZIP: $(Join-Path $releases $zipName) ($($archive.zip_bytes) bytes)"
    Write-Host "SHA-256: $($archive.sha256)"
    Write-Host "packaged_smoke: PASS; gpu_smoke: $gpuValidation"
    if ($gpuValidation -eq 'GPU_NOT_TESTED') { Write-Host 'Package can start; Qwen GPU was not tested.' }
    Write-Host 'This is a personal candidate package.'
    Write-Host "Report: $(Join-Path $releases $reportName)"
} catch {
    foreach ($path in $published) {
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
    }
    Write-Error $_
    exit 1
} finally {
    if ($stageCreatedByThisRun -and $stage) {
        try {
            Assert-OwnedStageDirectory $stage $releases
            Remove-Item -LiteralPath $stage -Recurse -Force
            $stage = $null
        } catch {
            Write-Warning "Could not safely clean this run's release staging directory; it was retained: $stage. Reason: $_"
        }
    }
    if ($cacheLock) { $cacheLock.Dispose() }
    Pop-Location
}
