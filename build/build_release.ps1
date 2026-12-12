param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [string]$OutputRoot = (Join-Path $PSScriptRoot "generated")
)

$ErrorActionPreference = "Stop"

$identityPath = Join-Path $Root "project_identity.json"
$packagePath = Join-Path $Root "datapackage.json"

if (-not (Test-Path $identityPath)) {
    throw "project_identity.json not found."
}

if (-not (Test-Path $packagePath)) {
    throw "datapackage.json not found."
}

$identity = Get-Content $identityPath -Raw | ConvertFrom-Json
$package = Get-Content $packagePath -Raw | ConvertFrom-Json

$projectVersion = $identity.release.project_version
$datasetVersion = $identity.release.dataset_version
$releaseStatus = $identity.release.release_status
$releaseDoi = $identity.release.release_doi
$conceptDoi = $identity.release.concept_doi

$isCandidate = $projectVersion -cmatch '^\d+\.\d+\.\d+-rc\.\d+$' -and
    $releaseStatus -ceq "release_candidate" -and $null -eq $releaseDoi
$isStable = $projectVersion -cmatch '^\d+\.\d+\.\d+$' -and
    $releaseStatus -ceq "published" -and $releaseDoi -cmatch '^10\.5281/zenodo\.[1-9]\d+$' -and
    $releaseDoi -cne $conceptDoi -and $releaseDoi -ceq $identity.current_public_release.release_doi

if ((-not $isCandidate -and -not $isStable) -or
    $datasetVersion -cnotmatch '^\d+\.\d+$' -or
    $package.version -cne $projectVersion -or $package.dataset_version -cne $datasetVersion -or
    $package.release_status -cne $releaseStatus -or $package.identifiers.release_doi -cne $releaseDoi) {
    throw "The package and identity must describe the same release."
}

$stage = Join-Path $OutputRoot "v$projectVersion"
if ((Test-Path -LiteralPath $stage) -and (Get-ChildItem -LiteralPath $stage -Force | Select-Object -First 1)) {
    throw "Release stage must be empty: $stage. Supply another -OutputRoot."
}

New-Item -ItemType Directory -Force -Path $stage | Out-Null

$textExtensions = @(
    ".json",
    ".jsonld",
    ".jsonl",
    ".csv",
    ".md",
    ".txt",
    ".psv",
    ".py",
    ".cff",
    ".ps1",
    ".yml",
    ".yaml"
)

function Copy-CanonicalFile {
    param(
        [string]$Source,
        [string]$Destination
    )

    $destinationDirectory = Split-Path -Parent $Destination

    if (-not (Test-Path $destinationDirectory)) {
        New-Item -ItemType Directory -Force -Path $destinationDirectory | Out-Null
    }

    $extension = [System.IO.Path]::GetExtension($Source).ToLowerInvariant()

    if ($textExtensions -contains $extension) {
        $text = Get-Content $Source -Raw
        $text = $text.Replace("`r`n", "`n").Replace("`r", "`n")

        [System.IO.File]::WriteAllText(
            $Destination,
            $text,
            [System.Text.UTF8Encoding]::new($false)
        )
    }
    else {
        Copy-Item $Source $Destination -Force
    }
}

function Copy-CanonicalFolder {
    param(
        [string]$RelativeFolder
    )

    $sourceFolder = Join-Path $Root $RelativeFolder

    if (-not (Test-Path $sourceFolder)) {
        throw "Required source folder missing: $RelativeFolder"
    }

    Get-ChildItem $sourceFolder -Recurse -File | ForEach-Object {
        $relativePath = [IO.Path]::GetRelativePath($sourceFolder, $_.FullName)
        $destination = Join-Path (Join-Path $stage $RelativeFolder) $relativePath

        Copy-CanonicalFile -Source $_.FullName -Destination $destination
    }
}

$coreFiles = @(
    "README.md",
    "CHANGELOG.md",
    "RELEASE_NOTES_v1.4.md",
    "RELEASE_NOTES_v1.5.md",
    "REVIEW_AND_AUTHORSHIP_POLICY.md",
    "RELEASE_NOTES_v1.6.0-rc.1.md",
    "LICENSE_DATA.txt",
    "LICENSE",
    "CITATION.cff",
    "CHECKSUMS-SHA256.txt",
    "DATASETS.md",
    "RAW_LINKS.md",
    "PROVENANCE.md",
    "DEPLOYMENT_CHECKLIST.md",
    "VALIDATION_SUMMARY.txt",
    "WEBSITE_PUBLICATION_MAP.md",
    "VERSION_HISTORY.md",
    "KNOWN_LIMITATIONS.md",
    "METADATA_CORRECTION_2026-08-07.md",
    "project_metadata.json",
    "project_identity.json",
    "supersession_registry.json",
    "provenance.generated.json",
    "datapackage.json",
    "DATA_DICTIONARY.md",
    "catalog.jsonld",
    "ro-crate-metadata.json",
    "manifest.json",
    "ai-reference.md",
    "llms.txt"
)

if ($isStable) { $coreFiles += "RELEASE_NOTES_v$projectVersion.md" }

foreach ($file in $coreFiles) {
    $source = Join-Path $Root $file

    if (-not (Test-Path $source)) {
        throw "Required source file missing: $file"
    }

    Copy-CanonicalFile `
        -Source $source `
        -Destination (Join-Path $stage $file)
}

$folders = @(
    "data",
    "corpus",
    "schemas",
    "methodology"
)

foreach ($folder in $folders) {
    Copy-CanonicalFolder -RelativeFolder $folder
}

$toolingFiles = @(
    "build/build_release.ps1",
    "build/generate_scientific_release.py",
    "build/generate_checksums.py",
    "build/generate_interoperability.ps1",
    "build/generate_catalog_jsonld.ps1",
    "build/generate_ro_crate.ps1",
    "build/generate_jsonl.ps1",
    "build/generate_project_identity.ps1",
    "build/generate_supersession_registry.ps1",
    "build/generate_provenance.ps1",
    "validation/validate_project_metadata.ps1"
)

foreach ($file in $toolingFiles) {
    $source = Join-Path $Root $file
    $destination = Join-Path $stage $file

    if (-not (Test-Path $source)) {
        throw "Required tooling file missing: $file"
    }

    Copy-CanonicalFile -Source $source -Destination $destination
}

foreach ($line in (Get-Content (Join-Path $stage "CHECKSUMS-SHA256.txt"))) {
    if ($line -cnotmatch '^([a-f0-9]{64})  ([a-zA-Z0-9_./-]+)$') {
        throw "Invalid candidate checksum line: $line"
    }
    $expectedHash = $Matches[1]
    $relative = $Matches[2]
    if ([IO.Path]::IsPathRooted($relative) -or $relative.Split("/") -contains "..") {
        throw "Unsafe staged checksum path: $relative"
    }
    $actualHash = (Get-FileHash -LiteralPath (Join-Path $stage $relative) -Algorithm SHA256).Hash
    if ($actualHash -ine $expectedHash) { throw "Staged checksum mismatch: $relative" }
}

$jsonErrors = @()

Get-ChildItem $stage -Recurse -File |
    Where-Object {
        $_.Extension -eq ".json" -or $_.Extension -eq ".jsonld"
    } |
    ForEach-Object {
        try {
            Get-Content $_.FullName -Raw | ConvertFrom-Json | Out-Null
        }
        catch {
            $jsonErrors += $_.FullName
        }
    }

$jsonlErrors = @()
$jsonlRecordCount = 0

Get-ChildItem $stage -Recurse -File -Filter "*.jsonl" |
    ForEach-Object {
        $jsonlFile = $_.FullName
        $lineNumber = 0

        Get-Content $jsonlFile | ForEach-Object {
            $lineNumber++

            if ([string]::IsNullOrWhiteSpace($_)) {
                return
            }

            try {
                $_ | ConvertFrom-Json | Out-Null
                $script:jsonlRecordCount++
            }
            catch {
                $script:jsonlErrors += "${jsonlFile}:$lineNumber"
            }
        }
    }

if ($jsonErrors.Count -gt 0 -or $jsonlErrors.Count -gt 0) {
    Write-Host ""
    Write-Host "RELEASE BUILD FAILED"
    Write-Host "--------------------"

    foreach ($file in $jsonErrors) {
        Write-Host "FAIL JSON:" $file
    }

    foreach ($record in $jsonlErrors) {
        Write-Host "FAIL JSONL:" $record
    }

    exit 1
}

$hashLines = Get-ChildItem $stage -Recurse -File |
    Where-Object {
        $_.Name -ne "BUILD_MANIFEST_SHA256.txt"
    } |
    ForEach-Object {
        $relative = [IO.Path]::GetRelativePath($stage, $_.FullName).Replace("\", "/")
        $hash = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
        [pscustomobject]@{path = $relative; hash = $hash}
    } |
    Sort-Object path |
    ForEach-Object { "$($_.hash)  $($_.path)" }

$manifestOut = Join-Path $stage "BUILD_MANIFEST_SHA256.txt"

[System.IO.File]::WriteAllText(
    $manifestOut,
    (($hashLines -join "`n") + "`n"),
    [System.Text.UTF8Encoding]::new($false)
)

$packageFileCount = (
    Get-ChildItem $stage -Recurse -File
).Count

Write-Host ""
Write-Host "RELEASE BUILD PASSED"
Write-Host "-------------------------------"
Write-Host "Project version:" $projectVersion
Write-Host "Dataset version:" $datasetVersion
Write-Host "Release status:" $releaseStatus
Write-Host "Release DOI:" $(if ($null -eq $releaseDoi) { "NULL" } else { $releaseDoi })
Write-Host "Concept DOI:" $conceptDoi
Write-Host "Data Package resources:" $package.resources.Count
Write-Host "JSONL records:" $jsonlRecordCount
Write-Host "JSON parse errors:" $jsonErrors.Count
Write-Host "JSONL parse errors:" $jsonlErrors.Count
Write-Host "Package files:" $packageFileCount
Write-Host "Generated package:"
Write-Host $stage
Write-Host "Build manifest:"
Write-Host $manifestOut

exit 0
