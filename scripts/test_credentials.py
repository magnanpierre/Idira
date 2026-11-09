"""Unit tests for the one switch in every workload. Nothing is called.

    python3 -m unittest discover -s scripts -p 'test_*.py'
"""

import importlib
import os
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "apps/workloads"))


def load(source):
    with mock.patch.dict(os.environ, {"CREDENTIAL_SOURCE": source}):
        from medcare import credentials
        return importlib.reload(credentials)


class CloudStore(unittest.TestCase):
    """A cloud app keeps its cloud's own store on both paths."""

    def candidates(self, source, env):
        credentials = load(source)
        with mock.patch.dict(os.environ, env), \
                mock.patch.object(credentials, "_aws_secret_db", side_effect=lambda n, s: {"source": s}) as read, \
                mock.patch.object(credentials, "_idira_secret", side_effect=AssertionError("must not read Idira directly")):
            return [c["source"] for c in credentials.database_candidates("tele")], read

    def test_both_paths_read_the_aws_secret_and_its_pair(self):
        for source in ("static", "idira"):
            found, _ = self.candidates(source, {"TELE_AWS_SECRET": "a", "TELE_AWS_SECRET_PAIR": "b"})
            self.assertEqual(found, ["a", "b"], source)

    def test_no_pair_is_one_account(self):
        found, _ = self.candidates("idira", {"TELE_AWS_SECRET": "a", "TELE_AWS_SECRET_PAIR": ""})
        self.assertEqual(found, ["a"])


class Others(unittest.TestCase):
    def test_idira_without_an_aws_secret_still_reads_the_synced_safe(self):
        credentials = load("idira")
        with mock.patch.dict(os.environ, {"EHR_IDIRA_DB": "data/vault/x"}), \
                mock.patch.object(credentials, "_idira_secret", return_value="v"):
            self.assertEqual(credentials.database_candidates("ehr")[0]["source"], "idira data/vault/x")

    def test_static_without_an_aws_secret_reads_its_file(self):
        credentials = load("static")
        with mock.patch.dict(os.environ, {"EHR_CONFIG": "/nonexistent"}):
            with self.assertRaises(credentials.CredentialError):
                credentials.database_candidates("ehr")


if __name__ == "__main__":
    unittest.main()
