# Scientific remediation and corpus methods

The v1.3 candidate revises all 111 rows across the eight v1.2 datasets. The editorial review addressed claim scope, measurement terminology, safety language, and citation-to-claim fit. The source hierarchy favors technical standards and regulators for definitions and safety, guidelines and systematic reviews for clinical evidence, original studies for demonstrated findings, and model-specific instructions for device labeling. This was an editorial evidence audit without independent medical review or a systematic search protocol.

The [record-level ledger](scientific-audit.generated.json) pairs each stable ID with its baseline citation, current references and inclusion decision. The [unresolved issues register](unresolved-scientific-issues.md) gives individual exclusion reasons. The [source register](scientific-sources.psv) records the third-party rights disposition for each cited work. When a permissive license could not be established, the source was treated as citation-only.

The [educational corpus manifest](../corpus/v1.3/manifest.json) identifies the UTF-8 JSONL file, counts, and SHA-256. Every document contains a stable record ID, original educational text, a common source identifier, and metadata for attribution, citations, language and traceability. Sources contribute bibliographic metadata only. Article prose, figures, tables, standards text, proprietary manuals and product copy are outside the corpus. This includes the linked hydrogen bottle study under CC BY-NC-SA 4.0 and manufacturer labeling carried in regulator records. The project applies CC BY 4.0 to its own corpus wording and identifies Holistix International in each document.

The corpus uses the [Dolma document format](https://github.com/allenai/dolma/blob/main/docs/data-format.md). Its license is among those listed in the [Common Pile license registry](https://github.com/r-three/common-pile/blob/main/common_pile/licenses.py). Any submission and acceptance are separate decisions.

From the repository root, using Python 3 and PowerShell 7.5 or later, run:

```powershell
python -B build/generate_scientific_release.py
pwsh -NoProfile -File build/generate_jsonl.ps1
pwsh -NoProfile -File build/generate_interoperability.ps1
pwsh -NoProfile -File build/generate_catalog_jsonld.ps1
pwsh -NoProfile -File build/generate_ro_crate.ps1
pwsh -NoProfile -File build/generate_project_identity.ps1
pwsh -NoProfile -File build/generate_supersession_registry.ps1
pwsh -NoProfile -File build/generate_provenance.ps1
python -B build/generate_checksums.py
python -B build/generate_scientific_release.py --check
python -B build/generate_checksums.py --check
pwsh -NoProfile -File validation/validate_project_metadata.ps1
pwsh -NoProfile -File build/build_release.ps1
```

The release builder writes a staged package with its own SHA-256 manifest. For a second build, supply another empty output location with `-OutputRoot` and compare the build manifests.
