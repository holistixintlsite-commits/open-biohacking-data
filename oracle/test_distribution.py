"""Offline tests for the public distribution validator."""
import io
import json
import unittest
import zipfile
from unittest.mock import patch

import distribution_check as v

REPO = "holistixintlsite-commits/open-biohacking-data"
PIN = "a" * 40
PATH = "data/datasets/v1.3/test-v1.3.csv"
URL = v.RAW + f"{REPO}/{PIN}/{PATH}"
PAYLOAD = b"record_id,value\nR1,corrected\n"


def zipped(files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    return buffer.getvalue()


class DistributionCheck(unittest.TestCase):
    def test_zip_accepts_canonical_or_one_wrapper(self):
        for prefix in ("", "release/"):
            v.archive_parity(zipped({prefix + PATH: PAYLOAD}), {PATH: PAYLOAD})

    def test_zip_rejects_title_only_count_and_duplicate(self):
        for files in ({"README.md": "v1.6.0"}, {PATH: "wrong"}, {PATH: PAYLOAD, "copy/" + PATH: PAYLOAD}):
            with self.assertRaises(v.Drift):
                v.archive_parity(zipped(files), {PATH: PAYLOAD})

    def test_fixed_paths_only(self):
        self.assertTrue(v.pinned_raw(URL, REPO, PATH))
        self.assertFalse(v.pinned_raw(URL.replace(PIN, "main"), REPO, PATH))
        self.assertFalse(v.pinned_raw(URL.replace(PIN, "v1.6.0"), REPO, PATH))
        self.assertFalse(v.pinned_raw(URL + "?redirect=1", REPO, PATH))
        self.assertFalse(v.pinned_raw("https://example.com/?from=" + URL, REPO, PATH))

    def test_rendered_schema_and_bytes_are_checked(self):
        schema = {"@graph": [{"@type": "schema:Dataset", "version": "1.3", "distribution": [
            {"@type": "https://schema.org/DataDownload", "contentUrl": URL}]}]}
        page = "https://www.example.com/index"
        markup = f'<a href="{URL}">CSV</a><script type="application/ld+json">{json.dumps(schema)}</script>'
        meta = {"project": {"project_version":"1.6.0"}, "identifiers": {"current_release_doi":"10.1234/demo"}}
        with patch.object(v, "fetch", side_effect=lambda u: ((markup+' 1.6.0 10.1234/demo').encode() if u==page else PAYLOAD, u)):
            v.check_shopify(page, [PATH], {PATH:PAYLOAD}, meta, REPO, True)
        with patch.object(v, "fetch", side_effect=lambda u: (markup.encode() if u==page else b"stale", u)):
            with self.assertRaisesRegex(v.Drift, "content differs"):
                v.check_shopify(page, [PATH], {PATH:PAYLOAD}, meta, REPO, False)

    def test_link_alone_is_not_rendered_structured_data(self):
        markup = f'<a href="{URL}">CSV</a>'
        with patch.object(v, "fetch", side_effect=lambda u: (markup.encode() if u=="https://example.com" else PAYLOAD, u)):
            with self.assertRaisesRegex(v.Drift, "Dataset/DataDownload"):
                v.check_shopify("https://example.com", [PATH], {PATH:PAYLOAD}, {}, REPO, False)

    def test_duplicate_stale_theme_schema_is_drift(self):
        page = "https://example.com/subject"
        stale = "https://cdn.shopify.com/s/files/1/files/test-v1-2.csv"
        schema = [{"@type":"Dataset", "version":"1.3", "distribution":[{"@type":"DataDownload","contentUrl":h}]}
                  for h in (URL, stale)]
        markup = f'<script type="application/ld+json">{json.dumps(schema)}</script>'
        with patch.object(v, "fetch", side_effect=lambda u: (markup.encode() if u==page else PAYLOAD, u)):
            with self.assertRaisesRegex(v.Drift, "competing stale or unpinned"):
                v.check_shopify(page, [PATH], {PATH:PAYLOAD}, {}, REPO, False)

    def test_stale_theme_version_fails_even_with_current_downloads(self):
        page = "https://example.com/subject"
        schema = [{"@type":"Dataset", "version":version,
                   "distribution":[{"@type":"DataDownload","contentUrl":URL}]}
                  for version in ("1.2", "1.3")]
        markup = f'<script type="application/ld+json">{json.dumps(schema)}</script>'
        with patch.object(v, "fetch", side_effect=lambda u: (markup.encode() if u==page else PAYLOAD, u)):
            with self.assertRaisesRegex(v.Drift, r"competing Dataset.version 1\.2; expected 1\.3"):
                v.check_shopify(page, [PATH], {PATH:PAYLOAD}, {}, REPO, False)

    def test_parent_project_version_is_not_a_subject_declaration(self):
        page = "https://example.com/subject"
        schema = {"@graph":[{"@type":"Dataset", "version":"1.3",
                             "distribution":[{"@type":"DataDownload","contentUrl":URL}],
                             "isPartOf":{"@type":"Dataset", "version":"1.6.0"}}]}
        markup = f'<script type="application/ld+json">{json.dumps(schema)}</script>'
        with patch.object(v, "fetch", side_effect=lambda u: (markup.encode() if u==page else PAYLOAD, u)):
            v.check_shopify(page, [PATH], {PATH:PAYLOAD}, {}, REPO, False)

    def test_unavailable_separate_from_drift(self):
        def unavailable():
            raise v.Unavailable("rate limited")
        def drift():
            raise v.Drift("stale")
        self.assertEqual(v.run_check(("x", unavailable))[1], "unavailable")
        self.assertEqual(v.run_check(("x", drift))[1], "drift")


if __name__ == "__main__":
    unittest.main()
