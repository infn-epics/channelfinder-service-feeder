import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import cfeeder  # noqa: E402

CF = "http://cf/ChannelFinder"


class Response:
    def __init__(self, status, payload=None):
        self.status_code, self._payload, self.text = status, payload, ""

    def json(self):
        return self._payload


class FakeCF:
    """ChannelFinder that answers reads to anybody and refuses writes with a wrong password."""

    def __init__(self, password="good", foreign=()):
        self.password, self.foreign = password, set(foreign)
        self.posts, self.written = [], []

    def get(self, url, params=None, auth=None):
        return Response(200, {})

    def post(self, url, json=None, auth=None, timeout=None):
        self.posts.append(json)
        if auth[1] != self.password or self.foreign & {c["name"] for c in json}:
            return Response(401)
        self.written += [c["name"] for c in json]
        return Response(200, json)


def run(cf, password, *options):
    """Runs the feeder on two IOCs of one PV each; returns its exit code."""
    with tempfile.TemporaryDirectory() as pvlists:
        for ioc in ("a", "b"):
            os.mkdir(os.path.join(pvlists, ioc))
            with open(os.path.join(pvlists, ioc, "pvlist.txt"), "w") as f:
                f.write(f"{ioc.upper()}:1\n")
        argv = ["cfeeder.py", pvlists, CF, "epics", password, "--no-pva", *options]
        with mock.patch.object(sys, "argv", argv), \
             mock.patch.object(cfeeder.requests, "get", cf.get), \
             mock.patch.object(cfeeder.requests, "post", cf.post):
            try:
                cfeeder.main()
            except SystemExit as e:
                return e.code
    return 0


class LoginTest(unittest.TestCase):
    def test_good_login_feeds_every_ioc(self):
        cf = FakeCF()
        self.assertEqual(run(cf, "good"), 0)
        self.assertEqual(cf.written, ["A:1", "B:1"])

    def test_refused_login_fails_the_job_before_any_other_request(self):
        cf = FakeCF()
        with self.assertLogs(cfeeder.logger, "ERROR") as logs:
            self.assertEqual(run(cf, "wrong"), 1)
        self.assertEqual(cf.posts, [[]])
        self.assertIn("refused the login of 'epics'", logs.output[0])
        self.assertNotIn("wrong", logs.output[0])

    def test_refused_login_stops_the_cleanup_too(self):
        cf = FakeCF()
        with mock.patch.object(cfeeder, "cleanup_stale_channels") as cleanup:
            self.assertEqual(run(cf, "wrong", "--cleanup-only", "--cleanup-days", "3"), 1)
        cleanup.assert_not_called()

    def test_a_channel_of_somebody_else_does_not_stop_the_others(self):
        cf = FakeCF(foreign=["A:1"])
        self.assertEqual(run(cf, "good"), 0)
        self.assertEqual(cf.written, ["B:1"])

    def test_service_that_does_not_answer_fails_the_job(self):
        cf = FakeCF()
        cf.post = mock.Mock(side_effect=cfeeder.requests.ConnectionError("refused"))
        self.assertEqual(run(cf, "good"), 1)

    def test_job_fails_when_most_iocs_fail_but_not_for_one(self):
        whole = cfeeder.process_ioc

        def broken(names):
            def process(ioc_name, **kwargs):
                if ioc_name in names:
                    raise RuntimeError("no PVA client")
                return whole(ioc_name=ioc_name, **kwargs)
            return process

        with mock.patch.object(cfeeder, "process_ioc", broken({"a"})):
            self.assertEqual(run(FakeCF(), "good"), 0)
        with mock.patch.object(cfeeder, "process_ioc", broken({"a", "b"})):
            self.assertEqual(run(FakeCF(), "good"), 1)

    def test_dry_run_needs_no_login(self):
        cf = FakeCF()
        with mock.patch.object(cfeeder, "prune_channels"):
            self.assertEqual(run(cf, "wrong", "--prune", "--dry-run"), 0)
        self.assertEqual(cf.posts, [])


if __name__ == "__main__":
    unittest.main()
