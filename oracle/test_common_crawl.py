import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock, patch

import common_crawl as monitor


TARGET = "https://www.holistixintl.com/pages/open-biohacking-data-index"
ARCHIVE = {
    "id": "CC-MAIN-2026-47",
    "cdx-api": "https://index.commoncrawl.org/CC-MAIN-2026-47-index",
    "from": "2026-11-06T12:17:38",
    "to": "2026-11-19T07:53:09",
}
CAPTURE = {
    "timestamp": "20261110121212",
    "digest": "EXAMPLE-TEST-DIGEST",
    "url": TARGET,
    "status": "200",
    "filename": "example-test.warc.gz",
    "offset": "10",
    "length": "20",
}


def response(value, status=200):
    return status, json.dumps(value).encode("utf-8")


class MonitorTests(unittest.TestCase):
    def test_catalogue_discovers_recent_indexes_and_validates_the_endpoint(self):
        client = Mock()
        old = dict(ARCHIVE, id="CC-MAIN-2026-04",
                   to="2026-01-25T14:05:40",
                   **{"cdx-api": "https://index.commoncrawl.org/CC-MAIN-2026-04-index"})
        client.fetch.return_value = response([old, ARCHIVE])
        self.assertEqual(monitor.discover(client, []), {ARCHIVE["id"]: ARCHIVE})
        bad = dict(ARCHIVE, **{"cdx-api": "https://other.example/index"})
        client.fetch.return_value = response([bad])
        with self.assertRaisesRegex(ValueError, "unexpected index endpoint"):
            monitor.discover(client, [])

    def test_captures_from_all_pages_keep_digests_and_warc_metadata(self):
        client = Mock()
        earlier = dict(CAPTURE, timestamp="20261109090909", status="301")
        client.fetch.side_effect = [
            response({"pages": 2, "blocks": 2}),
            response(earlier),
            response(CAPTURE),
        ]
        event, pause = monitor.check(client, ARCHIVE, TARGET, "page.open-data-index")
        self.assertFalse(pause)
        self.assertEqual(event["status"], "captures_found")
        self.assertEqual(event["archive_id"], ARCHIVE["id"])
        self.assertEqual(event["captures"], [earlier, CAPTURE])
        self.assertIn("checked_at_utc", event)
        queries = [parse_qs(urlsplit(call.args[0]).query) for call in client.fetch.call_args_list]
        self.assertEqual(queries[0]["url"], [TARGET])
        self.assertEqual(queries[0]["matchType"], ["exact"])
        self.assertEqual([query["page"] for query in queries[1:]], [["0"], ["1"]])

    def test_no_records_requires_a_valid_empty_response(self):
        cases = [
            (response({"pages": 0, "blocks": 0}), "no_records"),
            (response({"message": f"No Captures found for: {TARGET}"}, 404), "no_records"),
            (response({"message": "No handler"}, 404), "index_unavailable"),
            (response({"message": "No Captures found for: unrelated.example"}, 404), "index_unavailable"),
            ((404, b"<html>not found</html>"), "index_unavailable"),
            ((200, b"<html>gateway</html>"), "index_unavailable"),
            (response({"pages": 0, "blocks": 1}), "index_unavailable"),
            (response({"pages": monitor.MAX_PAGES + 1, "blocks": 9}), "index_unavailable"),
        ]
        for reply, expected in cases:
            with self.subTest(reply=reply):
                client = Mock()
                client.fetch.return_value = reply
                event, _ = monitor.check(client, ARCHIVE, TARGET, "target")
                self.assertEqual(event["status"], expected)

    def test_incomplete_pagination_keeps_the_observed_records(self):
        client = Mock()
        client.fetch.side_effect = [
            response({"pages": 2, "blocks": 2}), response(CAPTURE),
            monitor.IndexUnavailable("HTTP 503"),
        ]
        event, _ = monitor.check(client, ARCHIVE, TARGET, "target")
        self.assertEqual(event["status"], "index_unavailable")
        self.assertEqual(event["captures"], [CAPTURE])
        self.assertEqual(event["error"], "HTTP 503")

    def test_retry_budget_and_rate_limit(self):
        client = monitor.IndexClient(time.monotonic() + 20)
        requests = []
        errors = [
            HTTPError(ARCHIVE["cdx-api"], 503, "unavailable", {}, io.BytesIO())
            for _ in range(monitor.ATTEMPTS)
        ]
        with patch.object(monitor, "urlopen", side_effect=errors), patch.object(monitor.time, "sleep"):
            with self.assertRaisesRegex(monitor.IndexUnavailable, "HTTP 503"):
                client.fetch(ARCHIVE["cdx-api"], requests)
        self.assertEqual([request["http_status"] for request in requests], [503, 503, 503])

        error = HTTPError(ARCHIVE["cdx-api"], 429, "rate limited",
                          {"Retry-After": "120"}, io.BytesIO())
        with patch.object(monitor, "urlopen", side_effect=error) as fetch, patch.object(monitor.time, "sleep"):
            with self.assertRaises(monitor.IndexUnavailable) as caught:
                client.fetch(ARCHIVE["cdx-api"], [])
        self.assertTrue(caught.exception.pause)
        fetch.assert_called_once()

    def test_transport_failure_is_retried(self):
        client = monitor.IndexClient(time.monotonic() + 20)
        requests = []
        with patch.object(monitor, "urlopen", side_effect=TimeoutError("timed out")), \
                patch.object(monitor.time, "sleep"):
            with self.assertRaisesRegex(monitor.IndexUnavailable, "TimeoutError"):
                client.fetch(ARCHIVE["cdx-api"], requests)
        self.assertEqual(len(requests), monitor.ATTEMPTS)
        self.assertTrue(all("http_status" not in request for request in requests))

    def test_cache_survives_across_runs_and_skips_only_completed_pairs(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            journal = monitor.Journal(directory)
            base = {"kind": "query", "archive_id": ARCHIVE["id"],
                    "checked_at_utc": "2026-12-08T04:00:00+00:00"}
            journal.append(dict(base, canonical_url=TARGET, status="captures_found"))
            journal.append(dict(base, canonical_url="absent", status="no_records"))
            journal.append(dict(base, canonical_url="errored", status="index_unavailable"))
            next_run = monitor.Journal(directory)
            completed, history = next_run.cache()
            self.assertNotEqual(journal.path, next_run.path)
            self.assertEqual(completed, {(ARCHIVE["id"], TARGET), (ARCHIVE["id"], "absent")})
            self.assertEqual(monitor.pending_pairs(
                {ARCHIVE["id"]: ARCHIVE}, [TARGET, "absent", "errored", "new"], completed, history
            ), [(ARCHIVE["id"], "new"), (ARCHIVE["id"], "errored")])
            self.assertEqual(len(journal.path.read_text().splitlines()), 3)

    def test_canonical_registry_includes_all_dataset_pages(self):
        target_ids = set(monitor.load_targets(monitor.ROOT / "data/master/canonical_urls.json").values())
        data = json.loads((monitor.ROOT / "data/master/dataset_manifest.json").read_text(encoding="utf-8"))
        self.assertIn("page.open-data-index", target_ids)
        self.assertTrue({f'page.{row["dataset_id"]}' for row in data} <= target_ids)


if __name__ == "__main__":
    unittest.main()
