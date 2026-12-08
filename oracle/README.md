# ORACLE BLACK BOX

The monitor reads the [Holistix canonical URL registry](../data/master/canonical_urls.json), which includes the data index, all eight dataset reference pages, and the registered documentation and reference pages. It discovers archives from the [Common Crawl catalogue](https://index.commoncrawl.org/collinfo.json) and checks archives ending in June 2026 or later. Run a local check from the repository root with Python 3.10 or later.

```sh
python3 -B -m unittest discover -s oracle -v
python3 -B oracle/common_crawl.py
python3 -B oracle/common_crawl.py --latest
```

The GitHub Actions workflow runs on the public repository's standard Linux runner on Mondays at 13:23 UTC. Manual runs are available on the default branch after merge. Each run queries up to 32 archive–URL pairs in five minutes, with up to three attempts per request for transient failures. New pairs are checked first, starting with the newest archives. Deferred pairs and the least recently attempted failures are picked up in subsequent runs. A rate limit can end a run early.

Evidence lives in `oracle/evidence/`. Each JSONL journal lists the queries, archive identifiers and capture windows, UTC check times, and HTTP outcomes. Capture records retain the original CDX fields, including the capture timestamp, archived URL, status, digest when supplied, and WARC filename, offset, and length. The archived URL is preserved separately from the requested URL because the index may normalize URL variants. Consult the original archived status to distinguish successful responses from redirects and other captures. Index evidence alone cannot establish AI training inclusion.

- `captures_found` means the exact CDX query returned one or more captures.
- `no_records` means the index explicitly reported no captures or all returned pages were empty.
- `index_unavailable` means the check was incomplete. Any pages already received remain in the journal.
- `catalogue_unavailable` means archive discovery failed before queries could run.

Completed results serve as the cache across runs. Failed queries remain eligible for retry. Use `--evidence-dir` with a separate directory to recheck completed pairs without changing the existing journals. The workflow saves partial results when a live check fails and reports the failure in Actions. Evidence commits use the workflow token and a normal fast-forward push to the default branch. If the branch changes during a run, a rejected push leaves existing evidence intact and the next run retries the unsaved checks. Branch rules must allow the workflow token to update the evidence.
