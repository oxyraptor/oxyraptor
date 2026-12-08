import json
import tempfile
import unittest
import datetime as dt
from pathlib import Path
from unittest.mock import patch

from scripts import update_profile


class SanitizeMessageTests(unittest.TestCase):
    def test_removes_html_links_mentions_urls_and_markdown_controls(self):
        message = update_profile.sanitize_message(
            '<b>Hello</b> [click](https://example.com) @someone '
            "https://example.org **world**"
        )
        self.assertEqual(message, "Hello click world")

    def test_collapses_lines_and_limits_message_to_80_characters(self):
        message = update_profile.sanitize_message("x\n" + ("y" * 100))
        self.assertEqual(len(message), 80)
        self.assertNotIn("\n", message)


class GuestbookUpdateTests(unittest.TestCase):
    def test_keeps_only_the_five_newest_entries(self):
        with tempfile.TemporaryDirectory() as directory:
            readme = Path(directory) / "README.md"
            readme.write_text(
                "before\n"
                "<!-- GUESTBOOK:START -->\n"
                "```text\n"
                "#1 | one\n#2 | two\n#3 | three\n#4 | four\n#5 | five\n"
                "```\n"
                "<!-- GUESTBOOK:END -->\n"
                "after\n",
                encoding="utf-8",
            )
            event_path = Path(directory) / "event.json"
            event_path.write_text(
                json.dumps(
                    {
                        "issue": {
                            "number": 6,
                            "title": "guestbook: six",
                            "body": "unused",
                        }
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch.object(update_profile, "README", readme),
                patch.dict("os.environ", {"GITHUB_EVENT_PATH": str(event_path)}),
            ):
                update_profile.update_guestbook()

            updated = readme.read_text(encoding="utf-8")
            self.assertIn(
                "#2 | two\n#3 | three\n#4 | four\n#5 | five\n#6 | six", updated
            )
            self.assertNotIn("#1 | one", updated)

    def test_duplicate_issue_is_moved_to_the_newest_position(self):
        with tempfile.TemporaryDirectory() as directory:
            readme = Path(directory) / "README.md"
            readme.write_text(
                "<!-- GUESTBOOK:START -->\n"
                "```text\n#3 | original\n#4 | four\n```\n"
                "<!-- GUESTBOOK:END -->\n",
                encoding="utf-8",
            )
            event_path = Path(directory) / "event.json"
            event_path.write_text(
                json.dumps(
                    {
                        "issue": {
                            "number": 3,
                            "title": "guestbook: updated",
                            "body": "",
                        }
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch.object(update_profile, "README", readme),
                patch.dict("os.environ", {"GITHUB_EVENT_PATH": str(event_path)}),
            ):
                update_profile.update_guestbook()

            updated = readme.read_text(encoding="utf-8")
            self.assertIn("#4 | four\n#3 | updated", updated)
            self.assertEqual(updated.count("#3 | updated"), 1)

    def test_sanitizes_body_when_title_has_no_message(self):
        with tempfile.TemporaryDirectory() as directory:
            readme = Path(directory) / "README.md"
            readme.write_text(
                "<!-- GUESTBOOK:START -->\n"
                "```text\nNo visitors yet. Be the first!\n```\n"
                "<!-- GUESTBOOK:END -->\n",
                encoding="utf-8",
            )
            event_path = Path(directory) / "event.json"
            event_path.write_text(
                json.dumps(
                    {
                        "issue": {
                            "number": 7,
                            "title": "guestbook:",
                            "body": "<b>Hello</b> @friend [site](https://example.com)",
                        }
                    }
                ),
                encoding="utf-8",
            )
            with (
                patch.object(update_profile, "README", readme),
                patch.dict("os.environ", {"GITHUB_EVENT_PATH": str(event_path)}),
            ):
                update_profile.update_guestbook()

            updated = readme.read_text(encoding="utf-8")
            self.assertIn("#7 | Hello site", updated)
            self.assertNotIn("<b>", updated)


class ProfileStatsTests(unittest.TestCase):
    def test_sums_stars_and_selects_the_most_recent_release(self):
        def fake_api_request(path, token, allow_not_found=False):
            if path.startswith("/search/commits?"):
                return {"total_count": 23}
            if path.startswith("/users/"):
                return [
                    {"full_name": "oxyraptor/older", "name": "older", "stargazers_count": 4},
                    {"full_name": "oxyraptor/newer", "name": "newer", "stargazers_count": 6},
                ]
            if path.endswith("/older/releases/latest"):
                return {
                    "published_at": "2025-01-01T00:00:00Z",
                    "tag_name": "v1",
                }
            if path.endswith("/newer/releases/latest"):
                return {
                    "published_at": "2026-01-01T00:00:00Z",
                    "tag_name": "v2",
                }
            self.fail(f"Unexpected API path: {path}")

        with patch.object(update_profile, "api_request", side_effect=fake_api_request):
            year, commits, stars, latest = update_profile.get_stats("oxyraptor", "token")

        self.assertEqual(year, dt.datetime.now(dt.timezone.utc).year)
        self.assertEqual(commits, 23)
        self.assertEqual(stars, 10)
        self.assertEqual(latest, "newer: v2")


if __name__ == "__main__":
    unittest.main()
