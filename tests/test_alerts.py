"""Offline tests for alerts (no network: requests.post is mocked)."""
import os
import unittest
from unittest import mock

from propedge import alerts

PICK = {"player": "Drake London", "side": "YES", "line": 39.5, "stat": "rec_yds", "league": "nfl", "date": "2026-12-13",
        "venue": "kalshi", "cost": 0.70, "p_adj": 0.75, "cons_edge": 0.051}
LABELS = {"nfl": {"rec_yds": "Receiving yards"}}


class AlertTests(unittest.TestCase):
    def test_nothing_without_secrets(self):
        with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(alerts.requests, "post") as post:
            self.assertEqual(alerts.send([PICK], LABELS), 0)
            post.assert_not_called()

    def test_discord_and_ntfy(self):
        env = {"DISCORD_WEBHOOK_URL": "https://discord.example/hook", "NTFY_TOPIC": "abc123",
               "GITHUB_REPOSITORY": "Truppie/propedge"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(alerts.requests, "post") as post:
            self.assertEqual(alerts.send([PICK], LABELS), 2)
            discord, ntfy = post.call_args_list
            self.assertIn("Drake London OVER 39.5 Receiving yards", discord.kwargs["json"]["content"])
            self.assertEqual(ntfy.args[0], "https://ntfy.sh/abc123")
            self.assertEqual(ntfy.kwargs["headers"]["Click"], "https://truppie.github.io/propedge/#mm")

    def test_no_new_picks(self):
        with mock.patch.dict(os.environ, {"NTFY_TOPIC": "x"}), mock.patch.object(alerts.requests, "post") as post:
            self.assertEqual(alerts.send([], LABELS), 0)
            post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
