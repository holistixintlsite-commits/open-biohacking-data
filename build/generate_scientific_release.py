"""Build the reviewed data, registries, audit trail and Dolma corpus offline."""

import argparse
import csv
import hashlib
import io
import json
from collections import Counter
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
LICENSE = "CC-BY-4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
SOURCE = "holistix-open-biohacking-data"
AUTHOR = "Holistix International"
CONTRA_PREFIX = "HOL-PEMF-CONTRA-"


def load_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8-sig"))


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def read_rows(path, delimiter=","):
    with (ROOT / path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=delimiter, strict=True)
        rows = list(reader)
        if not rows or len(set(reader.fieldnames)) != len(reader.fieldnames):
            raise ValueError(f"Empty table or duplicate headers in {path}")
        if any(None in row or None in row.values() for row in rows):
            raise ValueError(f"Wrong field count in {path}")
        return reader.fieldnames, rows


def index(rows, key):
    result = {row[key]: row for row in rows}
    if len(result) != len(rows) or "" in result:
        raise ValueError(f"Empty or duplicate {key}")
    return result


def csv_text(fields, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue()


def build():
    metadata = load_json("project_metadata.json")
    candidate = metadata.get("release", metadata["release_candidate"])
    archive = metadata.get("previous_release", metadata["project"])
    previous_doi = archive.get("release_doi", metadata["identifiers"]["current_release_doi"])
    release_doi = candidate["release_doi"]
    version = candidate["dataset_version"]
    previous = archive["dataset_version"]
    reviewed = candidate["review_date"]
    repository = metadata["repositories"]["github"]
    _, source_rows = read_rows("methodology/scientific-sources.psv", "|")
    sources = index(source_rows, "id")
    _, audit_rows = read_rows("methodology/scientific-audit.psv", "|")
    audit = index(audit_rows, "record_id")
    if len(sources) != len({source["url"] for source in sources.values()}):
        raise ValueError("Duplicate citation URL")

    master = Path("data/master")
    previous_manifest = index(load_json("manifest.json")["datasets"], "slug")
    previous_dir = Path(f"data/datasets/v{previous}")
    dataset_dir = Path(f"data/datasets/v{version}")
    dataset_manifest = []
    aggregates, claims, evidence, safety, decisions, documents = [], [], [], [], [], []
    outputs = {}
    checked_ids = set()
    unresolved = [
        "# Unresolved scientific and coverage issues",
        "",
        f"Editorial review date {reviewed}. These records remain visible in the v{version} reference data for traceability. The corpus excludes them.",
        "",
        "| Record | Topic | Reason for exclusion |",
        "| --- | --- | --- |",
    ]
    topic_corrections = {
        "HOL-PEMF-CONTRA-0003": "Pregnancy and preconception",
        "HOL-PEMF-CONTRA-0007": "Cardiac conditions without an active implant",
        "HOL-PEMF-CONTRA-0012": "Pediatric use and skeletal maturity",
        "HOL-RL-DOSE-0003": "Radiant exposure and fluence",
        "NION-015": "Ozone exposure in occupied rooms",
    }

    for slug in sorted(previous_manifest):
        stem = f"{slug}-v{version}"
        old_stem = f"{slug}-v{previous}"
        old_path = previous_dir / f"{old_stem}.csv"
        fields, old_rows = read_rows(old_path)
        envelope = load_json(previous_dir / f"{old_stem}.json")
        old_json = index(envelope if isinstance(envelope, list) else envelope["records"], "record_id")
        if set(old_json) != {row["record_id"] for row in old_rows}:
            raise ValueError(f"Baseline CSV and JSON record IDs disagree: {slug}")
        csv_path = (dataset_dir / f"{stem}.csv").as_posix()
        json_path = (dataset_dir / f"{stem}.json").as_posix()
        corrected = []

        for old in old_rows:
            record_id = old["record_id"]
            if record_id in checked_ids:
                raise ValueError(f"Repeated baseline ID: {record_id}")
            checked_ids.add(record_id)
            review = audit[record_id]
            refs = review["sources"].split(",") if review["sources"] else []
            gap = review["evidence_gap"]
            if not review["meaning"] or (not refs and not gap):
                raise ValueError(f"Incomplete review: {record_id}")
            refs_data = [sources[ref] for ref in refs]
            primary = refs_data[0] if refs_data else {}
            status = "excluded" if gap else "included"
            if gap:
                unresolved.append(f"| `{record_id}` | {topic_corrections.get(record_id, old.get('topic', old.get('contraindication_or_caution')))} | {gap} |")
            row = old.copy()
            caution = record_id.startswith(CONTRA_PREFIX)
            topic_field = "contraindication_or_caution" if caution else "topic"
            topic = topic_corrections.get(record_id, row[topic_field])
            row[topic_field] = topic
            row["plain_language_note" if caution else "plain_language_meaning"] = review["meaning"]
            row["recommendation" if caution else "safety_note"] = review["safety"]
            if caution:
                row["risk_level"] = "Unresolved" if gap else "Device-specific caution"
            row.update(
                source_type=primary.get("source_type", "Editorial note"),
                evidence_level="Unresolved / out of scientific scope" if gap else "Supported within stated scope",
                last_reviewed=reviewed,
                notes=gap,
                source_name=primary.get("title", ""),
                source_url=primary.get("url", ""),
                citation_note="Supporting citations are indexed by record ID in the scientific audit ledger.",
            )
            if review["safety"]:
                row["medical_disclaimer_required"] = "Yes"

            corrected.append(row)
            aggregates.append({"record_id": record_id, "dataset_id": slug, "dataset_version": version, "record": row})
            claims.append({
                "claim_id": f"claim.{record_id}", "id": f"claim.{record_id}",
                "record_id": record_id, "subject_id": record_id, "dataset_id": slug,
                "statement": review["meaning"], "claim_type": row["claim_type"],
                "claim_text": review["meaning"], "risk_level": row.get("risk_level", "not_stated"),
                "evidence_status": row["evidence_level"],
                "evidence_id": f"evidence.{record_id}", "boundary_status": "requires_context",
                "commercial_relevance": row["commercial_relevance"], "status": row["evidence_level"],
            })
            evidence.append({
                "evidence_id": f"evidence.{record_id}", "record_id": record_id, "dataset_id": slug,
                "evidence_level": row["evidence_level"], "source_type": row["source_type"],
                "specific_citation": row["source_url"] or None,
                "source_ids": [f"source.{ref}" for ref in refs],
                "status": "scope_reviewed" if not gap else "excluded_from_corpus", "note": gap,
            })
            safety.append({
                "safety_id": f"safety.{record_id}", "record_id": record_id, "dataset_id": slug,
                "topic": topic, "risk_level": row.get("risk_level", "not_stated"),
                "safety_note": review["safety"], "medical_disclaimer_required": row["medical_disclaimer_required"],
                "status": "scope_reviewed" if not gap else "excluded_from_corpus",
            })
            decisions.append({
                "record_id": record_id, "dataset_id": slug, "topic": topic,
                "baseline_csv": old_path.as_posix(), "baseline_citation": old["source_url"],
                "baseline_csv_json_equal": old_json[record_id] == old,
                "candidate_json": json_path, "citations": [ref["url"] for ref in refs_data],
                "text_rights": "New project-authored wording, CC-BY-4.0", "third_party_use": "citation_metadata_only",
                "corpus_status": status, "exclusion_reason": gap or None,
            })
            if not gap:
                paragraphs = [topic, review["meaning"], review["safety"]]
                documents.append({
                    "id": record_id,
                    "text": "\n\n".join(value for value in paragraphs if value),
                    "source": SOURCE,
                    "metadata": {
                        "dataset_id": slug, "dataset_version": version, "language": "en",
                        "record_path": json_path, "license": LICENSE, "license_url": LICENSE_URL,
                        "attribution": f"{AUTHOR}, Holistix Open Biohacking Data Project",
                        "project_url": repository, "review_date": reviewed,
                        "citations": [ref["url"] for ref in refs_data],
                    },
                })

        if isinstance(envelope, list):
            envelope = corrected
        else:
            envelope.update(dataset_version=version, last_updated=reviewed, fields=fields, records=corrected)
        outputs[csv_path] = csv_text(fields, corrected)
        outputs[json_path] = json_text(envelope)
        dataset_manifest.append({
            "dataset_id": slug, "version": version, "json_file": json_path,
            "csv_file": csv_path, "status": "canonical" if release_doi else "canonical_release_candidate", "record_count": len(corrected),
        })

    if checked_ids != set(audit) or len(checked_ids) != 111 or len(dataset_manifest) != 8:
        raise ValueError("Audit must cover exactly the 111 baseline IDs in eight datasets")
    if {ref for row in audit_rows for ref in row["sources"].split(",") if ref} != set(sources):
        raise ValueError("Source registry and audit citations do not match")
    if not documents or len({row["text"] for row in documents}) != len(documents):
        raise ValueError("Corpus is empty or contains duplicate texts")

    for file, data in {
        "dataset_manifest": dataset_manifest, "all_dataset_records": aggregates,
        "claims_registry": claims, "evidence_registry": evidence, "safety_registry": safety,
        "sources_registry": [
            {"source_id": f"source.{ref}", "id": f"source.{ref}", "source_type": item["source_type"],
             "title": item["title"], "url": item["url"], "url_or_locator": item["url"],
             "third_party_rights": item["rights"],
             "reuse": "citation_metadata_only"}
            for ref, item in sorted(sources.items())
        ],
    }.items():
        outputs[(master / f"{file}.json").as_posix()] = json_text(data)

    manifest = load_json("manifest.json")
    manifest.update(
        project_release=f"v{candidate['project_version']}", dataset_version=f"v{version}",
        release_status=candidate["release_status"], archived_release=f"v{archive['project_version']}",
        last_major_dataset_update=reviewed, current_release_theme="Scientific data remediation",
        corpus_manifest=f"corpus/v{version}/manifest.json", audit_ledger="methodology/scientific-audit.generated.json",
    )
    for doc in manifest.get("documentation_files", []):
        if doc["file"] == "CHECKSUMS-SHA256.txt":
            doc["purpose"] = "SHA-256 index for the v1.3 datasets and interoperability assets." if release_doi else "SHA-256 index for the v1.3 candidate and interoperability assets."
        elif doc["file"] == "RAW_LINKS.md":
            doc["purpose"] = "Canonical v1.3 dataset paths and raw download links." if release_doi else "Canonical v1.3 dataset paths and raw links after branch integration."
    manifest["doi"] = {
        "version_doi": release_doi, "version_doi_url": f"https://doi.org/{release_doi}" if release_doi else None,
        "concept_doi": metadata["identifiers"]["concept_doi"],
        "concept_doi_url": f"https://doi.org/{metadata['identifiers']['concept_doi']}",
        "archived_release_doi": previous_doi,
        "archived_release_doi_url": f"https://doi.org/{previous_doi}",
        **{key: value for key, value in manifest["doi"].items() if key.startswith(("previous_", "superseded_"))},
    }
    for entry in dataset_manifest:
        current = previous_manifest[entry["dataset_id"]]
        current.update(
            version=f"v{version}", csv=entry["csv_file"], json=entry["json_file"],
            raw_csv=f"{repository.replace('github.com', 'raw.githubusercontent.com')}/main/{entry['csv_file']}",
            raw_json=f"{repository.replace('github.com', 'raw.githubusercontent.com')}/main/{entry['json_file']}",
            record_count=entry["record_count"],
        )
    outputs["manifest.json"] = json_text(manifest)

    corpus_dir = f"corpus/v{version}"
    corpus_path = f"{corpus_dir}/documents.jsonl"
    document_text = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in documents)
    outputs[corpus_path] = document_text
    outputs[f"{corpus_dir}/manifest.json"] = json_text({
        "format": "Dolma JSONL", "source": SOURCE, "dataset_version": version,
        "license": LICENSE, "license_url": LICENSE_URL, "publisher": AUTHOR,
        "dataset_records": len(checked_ids), "documents": len(documents),
        "excluded": len(checked_ids) - len(documents),
        "documents_by_dataset": dict(sorted(Counter(row["metadata"]["dataset_id"] for row in documents).items())),
        "path": "documents.jsonl", "bytes": len(document_text.encode("utf-8")),
        "sha256": hashlib.sha256(document_text.encode("utf-8")).hexdigest(),
        "audit_ledger": "methodology/scientific-audit.generated.json",
    })
    outputs["methodology/scientific-audit.generated.json"] = json_text({
        "review_date": reviewed, "dataset_version": version, "baseline_version": previous,
        "records": decisions,
    })
    outputs["methodology/unresolved-scientific-issues.md"] = "\n".join(unresolved) + "\n"
    return outputs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Check committed outputs without writing")
    args = parser.parse_args()
    drift = []
    outputs = build()
    for relative, content in outputs.items():
        path = ROOT / relative
        expected = content.encode("utf-8")
        if args.check:
            if not path.is_file() or path.read_bytes() != expected:
                drift.append(relative)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(expected)
    if drift:
        raise SystemExit("Scientific release output drift:\n" + "\n".join(drift))
    print(f"Scientific release verified: {len(outputs)} reproducible files.")


if __name__ == "__main__":
    main()
