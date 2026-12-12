param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"
$errors = @()

function Add-Error {
    param([string]$Message)
    $script:errors += $Message
}

function Require-File {
    param([string]$RelativePath)

    $path = Join-Path $Root $RelativePath

    if (-not (Test-Path $path)) {
        Add-Error "Required file missing: $RelativePath"
        return $null
    }

    return $path
}

# ---------------------------------
# Canonical project metadata
# ---------------------------------

$metadataPath = Require-File "project_metadata.json"

if ($metadataPath) {
    try {
        $m = Get-Content $metadataPath -Raw | ConvertFrom-Json
    }
    catch {
        Add-Error "project_metadata.json is invalid JSON."
        $m = $null
    }
}

if ($m) {
    if ($m.project.project_version -cnotmatch '^\d+\.\d+\.\d+$') {
        Add-Error "Unexpected project version: $($m.project.project_version)"
    }

    if ($m.project.dataset_version -cnotmatch '^\d+\.\d+$') {
        Add-Error "Unexpected dataset version: $($m.project.dataset_version)"
    }

    if ($m.project.release_status -ne "published") {
        Add-Error "Project release_status is not published."
    }

    if ($m.identifiers.current_release_doi -cnotmatch '^10\.5281/zenodo\.[1-9]\d+$' -or
        $m.identifiers.current_release_doi -cne $m.metadata_policy.current_release_doi_must_equal -or
        $m.identifiers.current_release_doi -ceq $m.identifiers.concept_doi) {
        Add-Error "Unexpected current release DOI: $($m.identifiers.current_release_doi)"
    }

    if ($m.identifiers.concept_doi -ne "10.5281/zenodo.20978709") {
        Add-Error "Unexpected concept DOI: $($m.identifiers.concept_doi)"
    }

    if ($m.license.identifier -ne "CC-BY-4.0") {
        Add-Error "Unexpected license identifier: $($m.license.identifier)"
    }

    if ($m.metadata_policy.canonical_source -ne "project_metadata.json") {
        Add-Error "Canonical metadata source is not project_metadata.json."
    }
}

# ---------------------------------
# Repository project.json
# ---------------------------------

$projectPath = Require-File "data\master\project.json"

if ($projectPath) {
    try {
        $project = Get-Content $projectPath -Raw | ConvertFrom-Json

        if ($m -and ($project.zenodo_latest -cne "https://zenodo.org/records/$($m.identifiers.current_release_doi.Split('.')[-1])" -or
            $project.zenodo_version -cne $m.project.project_version)) {
            Add-Error "Incorrect zenodo_latest in data\master\project.json: $($project.zenodo_latest)"
        }
    }
    catch {
        Add-Error "data\master\project.json is invalid JSON."
    }
}

# ---------------------------------
# v1.4 AI answer manifest
# ---------------------------------

$manifestPath = Require-File "data\master\holistix-ai-answer-manifest-v1.4.json"

if ($manifestPath) {
    try {
        $manifest = Get-Content $manifestPath -Raw | ConvertFrom-Json

        $current = $manifest.archive_and_provenance.current_archived_project_release
        $previous = $manifest.archive_and_provenance.previous_release

        if ($current.version -ne "1.4") {
            Add-Error "AI manifest current archived version is not 1.4."
        }

        if ($current.doi -ne "https://doi.org/10.5281/zenodo.21574706") {
            Add-Error "AI manifest current archived DOI is incorrect."
        }

        if ($previous.version -ne "1.3") {
            Add-Error "AI manifest previous release is not 1.3."
        }

        if ($previous.doi -ne "https://doi.org/10.5281/zenodo.21033668") {
            Add-Error "AI manifest previous release DOI is incorrect."
        }
    }
    catch {
        Add-Error "v1.4 AI answer manifest is invalid JSON."
    }
}

# ---------------------------------
# Canonical dataset manifest paths
# ---------------------------------

$datasetManifestPath = Require-File "data/master/dataset_manifest.json"

if ($datasetManifestPath -and $m) {
    $candidate = $m.release_candidate
    if ($candidate.project_version -cnotmatch '^\d+\.\d+\.\d+-rc\.\d+$' -or
        $candidate.dataset_version -cnotmatch '^\d+\.\d+$' -or
        $candidate.release_status -cne "release_candidate" -or $null -ne $candidate.release_doi) {
        Add-Error "Invalid release candidate identity or unexpected release DOI."
    }
    if ($m.release -and ($m.release.project_version -cne $m.project.project_version -or
        $m.release.dataset_version -cne $m.project.dataset_version -or
        $m.release.release_status -cne $m.project.release_status -or
        $m.release.release_doi -cne $m.identifiers.current_release_doi -or
        $m.previous_release.release_doi -ceq $m.release.release_doi -or
        $m.previous_release.dataset_version -ceq $m.release.dataset_version)) {
        Add-Error "Stable release and archive identity mismatch."
    }
    $active = $m.release ?? $candidate
    $datasetVersion = $active.dataset_version
    $datasetDirectory = "data/datasets/v$datasetVersion"
    $canonicalFiles = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    $seenPaths = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)

    Get-ChildItem -LiteralPath (Join-Path $Root $datasetDirectory) -File |
        Where-Object { $_.Extension -in @(".csv", ".json") } |
        ForEach-Object { [void]$canonicalFiles.Add("$datasetDirectory/$($_.Name)") }

    try {
        $datasetManifest = Get-Content -LiteralPath $datasetManifestPath -Raw | ConvertFrom-Json -NoEnumerate
    }
    catch {
        Add-Error "data/master/dataset_manifest.json is invalid JSON."
        $datasetManifest = $null
    }

    if ($datasetManifest -isnot [array] -or $datasetManifest.Count -eq 0) {
        Add-Error "data/master/dataset_manifest.json must contain a nonempty list of datasets."
    }

    foreach ($entry in $datasetManifest) {
        $datasetId = $entry.dataset_id
        if ($datasetId -isnot [string] -or $datasetId -cnotmatch '^[a-z0-9]+(?:-[a-z0-9]+)*\z' -or $entry.version -cne $datasetVersion) {
            Add-Error "Invalid dataset ID or version in dataset manifest: '$datasetId' (version '$($entry.version)')."
            continue
        }

        foreach ($extension in @("csv", "json")) {
            $field = "${extension}_file"
            $path = $entry.$field
            $expected = "$datasetDirectory/${datasetId}-v$datasetVersion.$extension"

            if ($path -isnot [string] -or $path -cne $expected) {
                Add-Error "Invalid dataset manifest path for '$datasetId' ($field): '$path'. Expected '$expected'."
            }
            elseif (-not $canonicalFiles.Contains($path)) {
                Add-Error "Dataset manifest path does not exist: $path"
            }
            elseif (-not $seenPaths.Add($path)) {
                Add-Error "Duplicate dataset manifest path: $path"
            }
        }
    }

    foreach ($path in $canonicalFiles) {
        if (-not $seenPaths.Contains($path)) {
            Add-Error "Canonical dataset file missing from dataset manifest: $path"
        }
    }
}

# ---------------------------------
# Required transparency files
# ---------------------------------

$requiredDocs = @(
    "README.md",
    "RELEASE_NOTES_v1.4.md",
    "LICENSE_DATA.txt",
    "VERSION_HISTORY.md",
    "KNOWN_LIMITATIONS.md",
    "METADATA_CORRECTION_2026-08-07.md"
)

foreach ($doc in $requiredDocs) {
    Require-File $doc | Out-Null
}

# ---------------------------------
# Detect stale current-release text
# Historical v1.3 references are allowed.
# ---------------------------------

$staleChecks = @(
    @{
        File = "VERSION_HISTORY.md"
        Text = "Current project trust-layer release: **v1.3**"
    },
    @{
        File = "VERSION_HISTORY.md"
        Text = "Current archived project release: **v1.3**"
    },
    @{
        File = "VERSION_HISTORY.md"
        Text = "Current version DOI for archived v1.3 release:"
    },
    @{
        File = "KNOWN_LIMITATIONS.md"
        Text = "Project release: v1.3"
    },
    @{
        File = "KNOWN_LIMITATIONS.md"
        Text = "Current archived release DOI for the v1.3 trust-layer release:"
    },
    @{
        File = "README.md"
        Text = "exact DOI for v1.4 should be added after"
    },
    @{
        File = "RELEASE_NOTES_v1.4.md"
        Text = "exact DOI for v1.4 will be assigned when"
    },
    @{
        File = "LICENSE_DATA.txt"
        Text = "License decision required before public v1.4 release"
    }
)

foreach ($check in $staleChecks) {
    $path = Join-Path $Root $check.File

    if (Test-Path $path) {
        $content = Get-Content $path -Raw

        if ($content.Contains($check.Text)) {
            Add-Error "Stale current-release metadata found in $($check.File): $($check.Text)"
        }
    }
}

# ---------------------------------
# Parse every repository JSON file
# Exclude .git only.
# ---------------------------------

$jsonErrors = @()

Get-ChildItem $Root -Recurse -File -Filter "*.json" |
    Where-Object {
        $_.FullName -notmatch '[\\/]\.git[\\/]'
    } |
    ForEach-Object {
        $jsonFile = $_.FullName

        try {
            Get-Content $jsonFile -Raw | ConvertFrom-Json | Out-Null
        }
        catch {
            $jsonErrors += $jsonFile
        }
    }

foreach ($file in $jsonErrors) {
    Add-Error "JSON parse failure: $file"
}

# ---------------------------------
# Result
# ---------------------------------

if ($errors.Count -gt 0) {
    Write-Host ""
    Write-Host "PROJECT METADATA VALIDATION FAILED"
    Write-Host "----------------------------------"

    foreach ($errorMessage in $errors) {
        Write-Host "FAIL: $errorMessage"
    }

    Write-Host ""
    Write-Host "Errors:" $errors.Count
    exit 1
}

Write-Host ""
Write-Host "PROJECT METADATA VALIDATION PASSED"
Write-Host "----------------------------------"
Write-Host "Project version:" $active.project_version
Write-Host "Dataset version:" $active.dataset_version
Write-Host "Archived release DOI:" $m.identifiers.current_release_doi
Write-Host "Concept DOI: 10.5281/zenodo.20978709"
Write-Host "License: CC-BY-4.0"
Write-Host "Repository JSON parse errors: 0"
Write-Host ""
Write-Host "No metadata drift detected."

exit 0
