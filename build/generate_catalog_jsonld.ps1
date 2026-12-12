param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"

$datapackagePath = Join-Path $Root "datapackage.json"
$outputPath = Join-Path $Root "catalog.jsonld"

if (-not (Test-Path $datapackagePath)) {
    throw "datapackage.json not found: $datapackagePath"
}

$package = Get-Content $datapackagePath -Raw | ConvertFrom-Json
$versionSuffix = "-v$([regex]::Escape($package.dataset_version))$"
$manifest = Get-Content (Join-Path $Root "manifest.json") -Raw | ConvertFrom-Json

$canonicalResources = @(
    $package.resources |
        Where-Object { $_.role -eq "canonical-subject-dataset" } |
        Sort-Object name
)

$groups = $canonicalResources |
    Group-Object {
        $_.name `
            -replace '-csv$','' `
            -replace '-json$',''
    } |
    Sort-Object Name

$datasets = foreach ($group in $groups) {

    $first = $group.Group | Select-Object -First 1

    $datasetSlug = $group.Name -replace $versionSuffix,''
    $entry = $manifest.datasets | Where-Object slug -CEQ $datasetSlug
    if (!$entry) { throw "No dataset manifest entry for $datasetSlug" }
    $datasetTitle = $entry.name
    $datasetUrl = $entry.page

    $distributions = foreach ($resource in ($group.Group | Sort-Object name)) {

        $rawUrl = "https://raw.githubusercontent.com/holistixintlsite-commits/open-biohacking-data/main/$($resource.path)"

        [ordered]@{
            "@type" = "DataDownload"
            name = $resource.name
            encodingFormat = $resource.mediatype
            contentUrl = $rawUrl
            contentSize = "$($resource.bytes) bytes"
            sha256 = ($resource.hash -replace '^sha256:','')
        }
    }

    $jsonlPath = "data/jsonl/v$($package.dataset_version)/$($group.Name).jsonl"
    $jsonl = $package.resources | Where-Object path -CEQ $jsonlPath
    if (!$jsonl) {
        throw "Missing JSONL distribution: $jsonlPath"
    }

    $jsonlRawUrl = "https://raw.githubusercontent.com/holistixintlsite-commits/open-biohacking-data/main/$jsonlPath"

    $distributions += [ordered]@{
        "@type" = "DataDownload"
        name = "$($group.Name)-jsonl"
        encodingFormat = $jsonl.mediatype
        contentUrl = $jsonlRawUrl
        contentSize = "$($jsonl.bytes) bytes"
        sha256 = ($jsonl.hash -replace '^sha256:','')
    }

    [ordered]@{
        "@type" = "Dataset"
        "@id" = $datasetUrl
        url = $datasetUrl
        name = $datasetTitle
        identifier = $group.Name
        version = $first.dataset_version
        isPartOf = [ordered]@{
            "@id" = "https://doi.org/10.5281/zenodo.20978709"
        }
        license = "https://creativecommons.org/licenses/by/4.0/"
        distribution = @($distributions)
    }
}

$catalog = [ordered]@{
    "@context" = "https://schema.org"
    "@type" = "DataCatalog"
    "@id" = "https://doi.org/10.5281/zenodo.20978709"
    name = "Holistix Open Biohacking Data Project"
    description = "Open structured reference data for wellness technologies, product specifications, safety information, evidence metadata, claim boundaries, provenance, and machine-readable product intelligence."
    url = "https://www.holistixintl.com/pages/open-biohacking-data-index"
    version = $package.version
    license = "https://creativecommons.org/licenses/by/4.0/"
    codeRepository = "https://github.com/holistixintlsite-commits/open-biohacking-data"
    dataset = @($datasets)
}
if ($package.identifiers.release_doi) {
    $catalog["identifier"] = "https://doi.org/$($package.identifiers.release_doi)"
}

[IO.File]::WriteAllText($outputPath, (($catalog | ConvertTo-Json -Depth 100).ReplaceLineEndings("`n") + "`n"))

Write-Host ""
Write-Host "JSON-LD CATALOG GENERATION PASSED"
Write-Host "---------------------------------"
Write-Host "Project version:" $package.version
Write-Host "Canonical datasets:" $datasets.Count
Write-Host "Catalog:" $outputPath
