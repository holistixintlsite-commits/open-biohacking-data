#!/usr/bin/env python3
"""Read-only parity checks for public Holistix release distributions."""
import argparse
import concurrent.futures
import csv
import functools
import hashlib
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = "https://raw.githubusercontent.com/"
MAX_BYTES = 24 * 1024 * 1024
CONFIGS = {"blue-light-therapy-reference-index": "blue-light-therapy",
           "hydrogen-water-reference-index": "hydrogen-water",
           "infrared-therapy-reference-index": "infrared-therapy",
           "negative-ion-safety-index": "negative-ion-safety",
           "pemf-contraindications-database": "pemf-contraindications",
           "pemf-frequency-index": "pemf-frequency",
           "red-light-dose-index": "red-light-dose",
           "terahertz-device-reference-index": "terahertz-device"}


class Drift(ValueError):
    """The service responded, but its distribution is out of sync."""


class Unavailable(RuntimeError):
    """The public endpoint did not permit verification."""


def need(condition, message):
    if not condition:
        raise Drift(message)


@functools.lru_cache(maxsize=128)
def fetch(url):
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={
                "User-Agent": "Holistix-public-distribution-check/1.0",
                "Accept-Encoding": "identity",
            })
            with urllib.request.urlopen(req, timeout=12) as response:
                data = response.read(MAX_BYTES + 1)
                if len(data) > MAX_BYTES:
                    raise Unavailable(f"response exceeded size limit: {url}")
                return data, response.url
        except urllib.error.HTTPError as exc:
            if exc.code in (404, 410):
                raise Drift(f"HTTP {exc.code}: {url}") from exc
            if exc.code in (429, 500, 502, 503, 504) and not attempt:
                time.sleep(1)
                continue
            raise Unavailable(f"HTTP {exc.code}: {url}") from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            if not attempt:
                time.sleep(1)
                continue
            raise Unavailable(f"request failed: {url}: {exc}") from exc


def public_json(url):
    b, _ = fetch(url)
    try:
        return json.loads(b)
    except ValueError as exc:
        raise Unavailable(f"not JSON: {url}") from exc


def local_json(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8-sig"))


def github_blob(data):
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def archive_member(archive, path):
    # Kaggle may wrap the archive in one directory, unlike Zenodo.
    options = [n for n in archive.namelist() if n == path or
               (n.endswith("/" + path) and n.count("/") == path.count("/") + 1)]
    need(len(options) == 1, f"archive requires exactly one {path}; found {len(options)}")
    info = archive.getinfo(options[0])
    need(info.file_size <= MAX_BYTES, f"archive member exceeds size limit: {path}")
    return archive.read(info)


def archive_parity(data, expected):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for path, canonical in expected.items():
                need(digest(archive_member(archive, path)) == digest(canonical),
                     f"archive file differs from canonical: {path}")
    except zipfile.BadZipFile as exc:
        raise Drift("download is not the expected ZIP archive") from exc


class Storefront(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.hrefs = set()
        self.schemas = []
        self._json = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a" and attrs.get("href"):
            self.hrefs.add(attrs["href"])
        if tag == "script" and (attrs.get("type") or "").lower() == "application/ld+json":
            self._json = []

    def handle_data(self, data):
        if self._json is not None:
            self._json.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._json is not None:
            try:
                self.schemas.append(json.loads("".join(self._json)))
            except ValueError:
                pass
            self._json = None


def objects(value, skip=()):
    if isinstance(value, dict):
        yield value
        for key, item in value.items():
            if key not in skip:
                yield from objects(item, skip)
    elif isinstance(value, list):
        for item in value:
            yield from objects(item, skip)


def is_type(value, name):
    t = value.get("@type", [])
    return any(x.rsplit("/", 1)[-1].rsplit(":", 1)[-1] == name
               for x in ([t] if isinstance(t, str) else t) if isinstance(x, str))


def distribution_urls(datasets):
    return {o["contentUrl"] for d in datasets for o in objects(d.get("distribution", []))
            if is_type(o, "DataDownload") and isinstance(o.get("contentUrl"), str)}


def pinned_raw(url, repo, path):
    if not isinstance(url, str):
        return False
    return bool(re.fullmatch(re.escape(RAW + repo + "/") + r"[0-9a-f]{40}/" +
                             re.escape(path), url))


def check_shopify(url, paths, expected, meta, repo, require_current_page):
    data, _ = fetch(url)
    html = data.decode("utf-8")
    doc = Storefront(html)
    # An isPartOf Dataset describes the parent project, not this subject.
    # Top-level, @graph and mainEntity subject declarations still all count.
    datasets = [o for o in objects(doc.schemas, skip=("isPartOf",)) if is_type(o, "Dataset")]
    distributions = distribution_urls(datasets)
    notes = []
    if not require_current_page:
        expected_version = re.search(r"/v(\d+\.\d+)/", paths[0]).group(1)
        versions = {str(d["version"]).removeprefix("v") for d in datasets if d.get("version") is not None}
        if expected_version not in versions:
            notes.append(f"Dataset.version {expected_version} missing")
        stale_versions = sorted(versions - {expected_version})
        if stale_versions:
            notes.append(f"competing Dataset.version {', '.join(stale_versions)}; expected {expected_version}")
    for path in paths:
        hrefs = sorted(h for h in doc.hrefs if pinned_raw(h, repo, path))
        schema_hrefs = sorted(h for h in distributions if pinned_raw(h, repo, path))
        if require_current_page and not hrefs:
            notes.append(f"no commit-pinned download link for {path}")
        if not schema_hrefs:
            notes.append(f"no commit-pinned Dataset/DataDownload for {path}")
        if not require_current_page:
            # One current page can render both its HTML Dataset and a theme Dataset
            # sourced from metafields. A stale duplicate must not pass unnoticed.
            stem = re.sub(r"-v\d+[.-]\d+$", "", Path(path).stem)
            old = [h for h in distributions if re.fullmatch(
                re.escape(stem) + r"-v\d+[.-]\d+" + re.escape(Path(path).suffix),
                Path(urllib.parse.urlsplit(h).path).name) and not pinned_raw(h, repo, path)]
            if old:
                notes.append(f"competing stale or unpinned Dataset/DataDownload for {path}")
        # Verify actual bytes at the selected SHA, not just URL shape.
        for h in sorted(set(hrefs + schema_hrefs)):
            raw, _ = fetch(h)
            if raw != expected[path]:
                notes.append(f"download content differs: {path}")
    if require_current_page:
        version = meta["project"]["project_version"]
        doi = meta["identifiers"]["current_release_doi"]
        if version not in html:
            notes.append(f"current project version {version} absent")
        if doi not in html:
            notes.append(f"current DOI {doi} absent")
    need(not notes, "; ".join(notes))
    return f"{len(paths)} current canonical download links verified"


def stable_version(project):
    v = project["project_version"]
    need(re.fullmatch(r"\d+\.\d+\.\d+", v) is not None, f"not a stable project version: {v}")
    return "v" + v


def github(repo, tag, expected):
    api = "https://api.github.com/repos/" + repo
    release = public_json(f"{api}/releases/tags/{tag}")
    need(release.get("tag_name") == tag and not release.get("draft") and
         not release.get("prerelease"), f"no stable release for {tag}")
    commit = public_json(f"{api}/commits/{tag}").get("sha", "")
    need(bool(re.fullmatch(r"[0-9a-f]{40}", commit)), f"unresolved tag: {tag}")
    tree_sha = public_json(f"{api}/git/commits/{commit}")["tree"]["sha"]
    tree = public_json(f"{api}/git/trees/{tree_sha}?recursive=1")
    need(not tree.get("truncated"), "GitHub returned a truncated release tree")
    by_path = {f["path"]: f["sha"] for f in tree["tree"] if f["type"] == "blob"}
    for path, b in expected.items():
        need(by_path.get(path) == github_blob(b), f"stable tag differs at {path}")
    zips = [a["browser_download_url"] for a in release.get("assets", [])
            if a["name"].lower().endswith(".zip")]
    if zips:
        artifact, _ = fetch(zips[0])
        archive_parity(artifact, expected)
    return f"{tag} at {commit[:12]}, {len(expected)} files match" + (
        "; release asset matches" if zips else "; no standalone ZIP attachment")


def zenodo(doi, version, expected):
    doi_url = "https://doi.org/" + doi
    record = doi.rsplit(".", 1)[-1]
    _, link = fetch(doi_url)
    parsed = urllib.parse.urlsplit(link)
    need(parsed.hostname == "zenodo.org" and parsed.path.rstrip("/") in
         (f"/records/{record}", f"/record/{record}"), "DOI resolves to another record")
    obj = public_json(f"https://zenodo.org/api/records/{record}")
    m = obj.get("metadata", {})
    need(obj.get("doi") == doi and str(m.get("version")).removeprefix("v") == version and
         m.get("access_right") == "open" and m.get("license", {}).get("id", "").lower() == "cc-by-4.0",
         "version, DOI, public access, or CC BY 4.0 metadata mismatch")
    files = [f for f in obj.get("files", []) if f["key"].lower().endswith(".zip")]
    need(len(files) == 1, "expected one public Zenodo ZIP")
    z, _ = fetch(files[0]["links"]["self"])
    recorded = files[0].get("checksum", "")
    if recorded.startswith("md5:"):
        need(recorded == "md5:" + hashlib.md5(z).hexdigest(), "Zenodo ZIP checksum mismatch")
    archive_parity(z, expected)
    return f"{doi} resolved, verified public archive and CC BY 4.0"


def hugging_face(repo, version, expected, counts):
    api = "https://huggingface.co/api/datasets/" + repo
    meta = public_json(api)
    commit = meta.get("sha", "")
    need(bool(re.fullmatch(r"[0-9a-f]{40}", commit)), "invalid current dataset revision")
    tree = public_json(f"{api}/tree/{commit}?recursive=true&expand=false")
    by_path = {f["path"]: f for f in tree if f["type"] == "file"}
    for path, b in expected.items():
        f = by_path.get(path, {})
        oid = f.get("lfs", {}).get("oid")
        need((oid == digest(b) if oid else f.get("oid") == github_blob(b)),
             f"dataset mirror differs at {path}")
    readme, _ = fetch(f"https://huggingface.co/datasets/{repo}/resolve/{commit}/README.md")
    need("v" + version in readme.decode("utf-8"), "dataset card lacks current project version")
    viewer = public_json("https://datasets-server.huggingface.co/size?dataset=" + repo)
    if viewer.get("pending"):
        raise Unavailable("Hugging Face Viewer is still processing")
    need(not viewer.get("failed"), "Hugging Face Viewer reported failed configurations")
    observed = {x["config"]: x["num_rows"] for x in viewer["size"]["configs"]}
    need(observed == counts, f"viewer record counts differ: {observed}")
    server = "https://datasets-server.huggingface.co/"
    parquet = public_json(server + "parquet?dataset=" + repo)
    if parquet.get("pending"):
        raise Unavailable("Hugging Face Parquet conversion is still processing")
    need(not parquet.get("failed") and
         {p["config"] for p in parquet.get("parquet_files", [])} == set(counts),
         "converted Parquet configurations differ")
    croissant = public_json(api + "/croissant")
    registered = {r.get("@id") for r in croissant.get("recordSet", [])}
    need(set(counts) <= registered, "Croissant metadata omits dataset configurations")
    search = public_json(server + "search?dataset=" + repo +
                         "&config=red-light-dose&split=train&query=irradiance")
    need(bool(search.get("rows")), "Hugging Face public search returned no red-light reference rows")
    return f"{len(counts)} viewer configurations, {sum(counts.values())} records; files, Parquet, Croissant, and search verified"


def load_expected(meta):
    ds = [d for d in local_json("data/master/dataset_manifest.json") if d["status"] == "canonical"]
    paths = [f"corpus/v{meta['project']['dataset_version']}/documents.jsonl"]
    counts = {}
    for entry in ds:
        csv_path, json_path = entry["csv_file"], entry["json_file"]
        dataset_version = meta["project"]["dataset_version"]
        need(entry["version"] == dataset_version,
             f"canonical manifest version differs: {entry['dataset_id']}")
        j = str(Path("data/jsonl") / ("v" + dataset_version) / (Path(csv_path).stem + ".jsonl"))
        paths += [csv_path, json_path, j]
        n = sum(1 for _ in csv.DictReader(io.StringIO((ROOT / csv_path).read_text(encoding="utf-8-sig"))))
        need(n == entry["record_count"], f"canonical CSV count differs: {csv_path}")
        counts[CONFIGS[entry["dataset_id"]]] = n
    need(sum(counts.values()) == meta["release_counts"]["dataset_records"],
         "total canonical CSV count differs from release metadata")
    return ds, counts, {p:(ROOT / p).read_bytes() for p in paths}


def run_check(item):
    name, call = item
    try:
        return name, "pass", call()
    except Drift as exc:
        return name, "drift", str(exc)
    except Unavailable as exc:
        return name, "unavailable", str(exc)
    except (ValueError, TypeError, KeyError, OSError) as exc:
        return name, "unavailable", f"unexpected service response: {exc}"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--platform", action="append", choices=["github", "shopify", "zenodo", "huggingface", "kaggle"])
    p.add_argument("--json", action="store_true", help="emit machine-readable status")
    args = p.parse_args()
    meta = local_json("project_metadata.json")
    ds, counts, expected = load_expected(meta)
    canonical = meta["repositories"]
    repo = urllib.parse.urlsplit(canonical["github"]).path.strip("/")
    hf = urllib.parse.urlsplit(canonical["hugging_face"]).path.removeprefix("/datasets/")
    kaggle = urllib.parse.urlsplit(canonical["kaggle"]).path.removeprefix("/datasets/").strip("/")
    version = meta["project"]["project_version"]
    doi = meta["identifiers"]["current_release_doi"]
    url_map = {o["id"].removeprefix("page."): o["canonical_url"]
               for o in local_json("data/master/canonical_urls.json")}
    pemf = next(o for o in ds if o["dataset_id"] == "pemf-frequency-index")
    all_links = [o[ext] for o in ds for ext in ("json_file", "csv_file")]
    jobs = [
        ("github", "GitHub stable release", lambda: github(repo, stable_version(meta["project"]), expected)),
        ("zenodo", "Zenodo version DOI", lambda: zenodo(doi, version, expected)),
        ("huggingface", "Hugging Face mirror", lambda: hugging_face(hf, version, expected, counts)),
        ("kaggle", "Kaggle latest archive", lambda: (
            archive_parity(fetch(f"https://www.kaggle.com/api/v1/datasets/download/{kaggle}")[0], expected)
            or f"all {len(expected)} files match canonical bytes")),
        ("shopify", "Shopify central index", lambda: check_shopify(meta["project"]["website"], all_links, expected, meta, repo, True)),
        ("shopify", "Shopify printable PEMF chart", lambda: check_shopify(
            "https://www.holistixintl.com/pages/pemf-frequency-chart-downloadable",
            [pemf["csv_file"], pemf["json_file"]], expected, meta, repo, True)),
    ]
    for d in ds:
        jobs.append(("shopify", "Shopify rendered " + d["dataset_id"], lambda d=d: check_shopify(
            url_map[d["dataset_id"]], [d["csv_file"], d["json_file"]], expected, meta, repo, False)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(run_check, [(name, check) for platform, name, check in jobs
                                            if not args.platform or platform in args.platform]))
    if args.json:
        print(json.dumps([dict(check=n, status=s, result=m) for n, s, m in results], indent=2))
    else:
        for name, status, message in results:
            print(f"{status.upper():11} {name}: {message}")
    return int(any(status != "pass" for _, status, _ in results))


if __name__ == "__main__":
    sys.exit(main())
