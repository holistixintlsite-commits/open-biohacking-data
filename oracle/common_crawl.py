"""Record Common Crawl CDX evidence for the canonical Holistix pages."""

import argparse
from collections import Counter
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from uuid import uuid4


ROOT = Path(__file__).resolve().parents[1]
CATALOGUE = "https://index.commoncrawl.org/collinfo.json"
ARCHIVE_ID = re.compile(r"CC-MAIN-\d{4}-\d{2}")
FIRST_MONTH = date(2026, 6, 1)
COMPLETE = {"captures_found", "no_records"}
MAX_BODY = 2 * 1024 * 1024
MAX_PAGES = 8
ATTEMPTS = 3
MAX_RETRY_WAIT = 15
USER_AGENT = "Holistix-Oracle-Black-Box/1.0 (+https://github.com/holistixintlsite-commits/open-biohacking-data)"


def utc_now():
    return datetime.now(timezone.utc)


def timestamp():
    return utc_now().isoformat(timespec="seconds")


def retry_delay(header, fallback):
    if not header:
        return fallback
    try:
        return max(fallback, int(header))
    except ValueError:
        try:
            return max(fallback, (parsedate_to_datetime(header) - utc_now()).total_seconds())
        except (TypeError, ValueError):
            return fallback


def read_body(response):
    body = response.read(MAX_BODY + 1)
    if len(body) > MAX_BODY:
        raise ValueError("response exceeded byte limit")
    return body


class IndexUnavailable(Exception):
    def __init__(self, message, pause=False):
        super().__init__(message)
        self.pause = pause


class IndexClient:
    def __init__(self, deadline):
        self.deadline = deadline
        self.next_request = 0

    def fetch(self, url, requests):
        for attempt in range(ATTEMPTS):
            wait = max(0, self.next_request - time.monotonic())
            if time.monotonic() + wait >= self.deadline:
                raise IndexUnavailable("run time limit reached", pause=True)
            time.sleep(wait)
            self.next_request = time.monotonic() + 0.75
            request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
            try:
                with urlopen(request, timeout=max(0.001, min(10, self.deadline - time.monotonic()))) as response:
                    body = read_body(response)
                    requests.append({"url": url, "http_status": response.status})
                    return response.status, body
            except HTTPError as exc:
                with exc:
                    code = exc.code
                    requests.append({"url": url, "http_status": code})
                    if code == 404:
                        try:
                            return code, read_body(exc)
                        except (ValueError, OSError, HTTPException) as error:
                            raise IndexUnavailable(str(error)) from error
                    delay = retry_delay(exc.headers.get("Retry-After"), 2 ** attempt)
                message = f"HTTP {code}"
                if code not in {408, 429} and not 500 <= code <= 599:
                    raise IndexUnavailable(message)
                if delay > MAX_RETRY_WAIT or attempt == ATTEMPTS - 1:
                    raise IndexUnavailable(message, pause=(code == 429 or delay > MAX_RETRY_WAIT))
            except (OSError, URLError, HTTPException) as exc:
                reason = getattr(exc, "reason", exc)
                message = f"transport error ({type(reason).__name__}): {reason}"
                requests.append({"url": url, "error": message})
                if attempt == ATTEMPTS - 1:
                    raise IndexUnavailable(message) from exc
                delay = 2 ** attempt
            except ValueError as exc:
                requests.append({"url": url, "error": str(exc)})
                raise IndexUnavailable(str(exc)) from exc
            self.next_request = max(self.next_request, time.monotonic() + delay)


def load_targets(path):
    rows = json.loads(path.read_text(encoding="utf-8"))
    targets = {}
    for row in rows:
        target = row["canonical_url"]
        parsed = urlsplit(target)
        if (parsed.scheme != "https" or parsed.netloc != "www.holistixintl.com"
                or not parsed.path.startswith("/pages/") or parsed.fragment):
            raise ValueError(f"invalid canonical Holistix page: {target}")
        targets[target] = row["id"]
    if not targets:
        raise ValueError("canonical URL registry is empty")
    return targets


def discover(client, requests):
    code, body = client.fetch(CATALOGUE, requests)
    if code != 200:
        raise IndexUnavailable(f"catalogue HTTP {code}")
    entries = json.loads(body)
    if not isinstance(entries, list) or not entries:
        raise ValueError("empty or invalid Common Crawl catalogue")
    archives = {}
    for entry in entries:
        archive_id = entry["id"]
        if not ARCHIVE_ID.fullmatch(archive_id):
            continue
        endpoint = f"https://index.commoncrawl.org/{archive_id}-index"
        if entry["cdx-api"] != endpoint:
            raise ValueError(f"unexpected index endpoint for {archive_id}")
        if date.fromisoformat(entry["to"][:10]) >= FIRST_MONTH:
            datetime.fromisoformat(entry["from"])
            archives[archive_id] = entry
    if not archives:
        raise ValueError("catalogue contains no eligible Common Crawl indexes")
    return archives


def explicit_miss(code, body, target):
    if code != 404:
        return False
    try:
        error = json.loads(body)
    except (UnicodeError, ValueError):
        return False
    if not isinstance(error, dict):
        return False
    message = error.get("message", error.get("error"))
    return message == f"No Captures found for: {target}"


def parse_captures(body):
    records = []
    for line in body.splitlines():
        if not line.strip():
            continue
        record = json.loads(line)
        if (not isinstance(record, dict)
                or not re.fullmatch(r"\d{14}", str(record.get("timestamp", "")))
                or not str(record.get("url", "")).startswith(("http://", "https://"))):
            raise ValueError("invalid CDX capture record")
        records.append(record)
    return records


def check(client, archive, target, target_id):
    requests, captures = [], []
    event = {
        "archive_id": archive["id"],
        "archive_from": archive["from"],
        "archive_to": archive["to"],
        "canonical_url": target,
        "target_id": target_id,
        "requests": requests,
        "captures": captures,
    }
    query = {"url": target, "matchType": "exact", "output": "json"}
    endpoint = archive["cdx-api"] + "?"
    pause = False
    try:
        code, body = client.fetch(endpoint + urlencode(dict(query, showNumPages="true")), requests)
        if explicit_miss(code, body, target):
            pages = 0
        elif code == 200:
            metadata = json.loads(body)
            pages = metadata.get("pages") if isinstance(metadata, dict) else None
            if type(pages) is not int or not 0 <= pages <= MAX_PAGES:
                raise ValueError("invalid page count or page limit exceeded")
            if pages == 0 and metadata.get("blocks") != 0:
                raise ValueError("inconsistent CDX page count")
        else:
            raise IndexUnavailable(f"unexpected page-count response (HTTP {code})")

        for page in range(pages):
            code, body = client.fetch(endpoint + urlencode(dict(query, page=page)), requests)
            if code == 200:
                captures.extend(parse_captures(body))
            elif not explicit_miss(code, body, target):
                raise IndexUnavailable(f"unexpected CDX response (HTTP {code})")
        event["status"] = "captures_found" if captures else "no_records"
    except (IndexUnavailable, ValueError) as exc:
        event.update(status="index_unavailable", error=str(exc))
        pause = getattr(exc, "pause", False)
    event["checked_at_utc"] = timestamp()
    return event, pause


class Journal:
    def __init__(self, directory):
        self.directory = directory
        self.path = directory / f"{utc_now():%Y%m%dT%H%M%SZ}-{uuid4().hex[:8]}.jsonl"
        self.lines = []

    def cache(self):
        completed = set()
        last_attempt = {}
        for path in sorted(self.directory.glob("*.jsonl")):
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    event = json.loads(line)
                    if event["kind"] != "query":
                        continue
                    key = (event["archive_id"], event["canonical_url"])
                    checked_at = event["checked_at_utc"]
                    last_attempt[key] = max(last_attempt.get(key, ""), checked_at)
                    if event["status"] in COMPLETE:
                        completed.add(key)
        return completed, last_attempt

    def append(self, event):
        self.lines.append(json.dumps(event, sort_keys=True, ensure_ascii=True) + "\n")
        self.directory.mkdir(parents=True, exist_ok=True)
        staging = self.path.with_suffix(".tmp")
        staging.write_text("".join(self.lines), encoding="utf-8", newline="\n")
        staging.replace(self.path)


def pending_pairs(archives, targets, completed, last_attempt):
    newest_first = [
        (archive_id, target)
        for archive_id in sorted(archives, reverse=True)
        for target in targets
    ]
    return sorted(
        (pair for pair in newest_first if pair not in completed),
        key=lambda pair: last_attempt.get(pair, ""),
    )


def run(args):
    targets = load_targets(ROOT / "data/master/canonical_urls.json")
    journal = Journal(args.evidence_dir)
    completed, last_attempt = journal.cache()
    client = IndexClient(time.monotonic() + args.max_seconds)
    requests = []
    try:
        archives = discover(client, requests)
    except (IndexUnavailable, ValueError, TypeError, KeyError) as exc:
        journal.append({
            "kind": "discovery", "status": "catalogue_unavailable", "error": str(exc),
            "checked_at_utc": timestamp(), "requests": requests,
        })
        print(f"Catalogue unavailable: {exc}. Evidence: {journal.path}", file=sys.stderr)
        return 2

    if args.latest:
        archives = {max(archives): archives[max(archives)]}
    pending = pending_pairs(archives, targets, completed, last_attempt)
    cached = len(archives) * len(targets) - len(pending)
    counts = Counter()
    print(f"Discovered {len(archives)} selected indexes for {len(targets)} canonical URLs.", flush=True)
    for archive_id, target in pending[:args.max_queries]:
        if time.monotonic() >= client.deadline:
            break
        event, pause = check(client, archives[archive_id], target, targets[target])
        if not counts:
            journal.append({
                "kind": "discovery", "status": "catalogue_available",
                "checked_at_utc": timestamp(), "requests": requests,
                "archive_ids": sorted(archives), "canonical_url_count": len(targets),
            })
        journal.append(dict(event, kind="query"))
        counts[event["status"]] += 1
        detail = event.get("error", f'{len(event["captures"])} captures')
        print(f'{archive_id} {target}: {event["status"]} ({detail})', flush=True)
        if pause:
            break

    attempted = sum(counts.values())
    print(f"Checked {attempted}, cached {cached}, deferred {len(pending) - attempted}; "
          f"found {counts['captures_found']}, absent {counts['no_records']}, "
          f"unavailable {counts['index_unavailable']}.")
    if attempted:
        print(f"Evidence: {journal.path}")
    return 2 if counts["index_unavailable"] else 0


def positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence-dir", type=Path, default=ROOT / "oracle/evidence")
    parser.add_argument("--max-queries", type=positive_int, default=32)
    parser.add_argument("--max-seconds", type=positive_int, default=300)
    parser.add_argument("--latest", action="store_true", help="only check the newest available archive")
    return run(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())
