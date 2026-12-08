#!/usr/bin/env python3
"""Update the profile README from guestbook issues and GitHub's public API."""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"
API_URL = "https://api.github.com"
GUESTBOOK_START = "<!-- GUESTBOOK:START -->"
GUESTBOOK_END = "<!-- GUESTBOOK:END -->"
STATS_START = "<!-- PROFILE_STATS:START -->"
STATS_END = "<!-- PROFILE_STATS:END -->"
THANK_YOU = (
    "Thanks for signing the guestbook! "
    "Your message has been added to the Recent Visitors log."
)
ENTRY_PATTERN = re.compile(r"^#(\d+) \| (.*)$")
HTML_TAG_PATTERN = re.compile(r"<[^>]*>")
MARKDOWN_LINK_PATTERN = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
MENTION_PATTERN = re.compile(r"(?<![\w])@[\w-]+")
URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)


def sanitize_message(value: str) -> str:
    """Reduce untrusted input to one safe, plain-text line of at most 80 chars."""
    value = html.unescape(value)
    value = HTML_TAG_PATTERN.sub("", value)
    value = MARKDOWN_LINK_PATTERN.sub(r"\1", value)
    value = MENTION_PATTERN.sub("", value)
    value = URL_PATTERN.sub("", value)
    safe_chars = []
    for char in value:
        if char.isalnum() or char.isspace() or char in ".,!?'-_:;()":
            safe_chars.append(char)
    return " ".join("".join(safe_chars).split())[:80].strip()


def read_text_preserving_newlines(path: Path) -> tuple[str, str]:
    with path.open("r", encoding="utf-8", newline="") as file:
        text = file.read()
    newline = "\r\n" if "\r\n" in text else "\n"
    return text, newline


def replace_section(
    text: str, start: str, end: str, replacement: str, newline: str
) -> str:
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError(f"README must contain exactly one {start} and {end} marker")
    start_index = text.index(start) + len(start)
    end_index = text.index(end)
    if start_index > end_index:
        raise ValueError(f"README markers are out of order: {start}, {end}")
    return text[:start_index] + newline + replacement + newline + text[end_index:]


def save_readme(text: str) -> None:
    with README.open("w", encoding="utf-8", newline="") as file:
        file.write(text)


def read_event() -> dict:
    event_path = os.environ.get("GITHUB_EVENT_PATH")
    if not event_path:
        raise RuntimeError("GITHUB_EVENT_PATH is not set")
    with open(event_path, encoding="utf-8") as file:
        return json.load(file)


def update_guestbook() -> int:
    event = read_event()
    issue = event.get("issue", {})
    issue_number = issue.get("number")
    if not isinstance(issue_number, int) or issue_number < 1:
        raise ValueError("The event does not contain a valid issue number")
    title = issue.get("title", "")
    body = issue.get("body") or ""
    if not isinstance(title, str) or not isinstance(body, str):
        raise ValueError("Issue title and body must be text")
    prefix = "guestbook:"
    if not title.casefold().startswith(prefix):
        raise ValueError("Issue title must start with 'guestbook:'")

    message = sanitize_message(title[len(prefix):])
    if not message:
        message = sanitize_message(body)
    if not message:
        raise ValueError("Issue has no usable guestbook message after sanitization")

    text, newline = read_text_preserving_newlines(README)
    if text.count(GUESTBOOK_START) != 1 or text.count(GUESTBOOK_END) != 1:
        raise ValueError("README guestbook markers are missing or duplicated")
    start_index = text.index(GUESTBOOK_START) + len(GUESTBOOK_START)
    end_index = text.index(GUESTBOOK_END)
    if start_index > end_index:
        raise ValueError("README guestbook markers are out of order")

    existing = text[start_index:end_index].splitlines()
    entries = []
    for line in existing:
        match = ENTRY_PATTERN.fullmatch(line.strip())
        if match and int(match.group(1)) != issue_number:
            entries.append((int(match.group(1)), match.group(2)))
    entries.append((issue_number, message))
    entries = entries[-5:]

    log_lines = (
        [f"#{number} | {entry}" for number, entry in entries]
        if entries
        else ["No visitors yet. Be the first!"]
    )
    content = newline.join(["```text", *log_lines, "```"])
    updated = replace_section(text, GUESTBOOK_START, GUESTBOOK_END, content, newline)
    if updated != text:
        save_readme(updated)
    return issue_number


def api_request(
    path: str,
    token: str,
    method: str = "GET",
    data: dict | None = None,
    allow_not_found: bool = False,
):
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "profile-readme-updater",
    }
    payload = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(f"{API_URL}{path}", data=payload, headers=headers, method=method)
    try:
        with urlopen(request, timeout=30) as response:
            content = response.read()
    except HTTPError as error:
        if allow_not_found and error.code == 404:
            return None
        detail = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"GitHub API returned HTTP {error.code} for {method} {path}: {detail}"
        ) from error
    except URLError as error:
        raise RuntimeError(f"GitHub API request failed for {path}: {error}") from error
    return json.loads(content) if content else None


def github_context() -> tuple[str, str, str]:
    token = os.environ.get("GITHUB_TOKEN")
    repository = os.environ.get("GITHUB_REPOSITORY")
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER")
    if not token or not repository or not owner:
        raise RuntimeError(
            "GITHUB_TOKEN, GITHUB_REPOSITORY, and GITHUB_REPOSITORY_OWNER are required"
        )
    return token, repository, owner


def finalize_guestbook() -> None:
    token, repository, _ = github_context()
    event = read_event()
    issue_number = event.get("issue", {}).get("number")
    if not isinstance(issue_number, int) or issue_number < 1:
        raise ValueError("The event does not contain a valid issue number")

    comments = api_request(
        f"/repos/{repository}/issues/{issue_number}/comments?per_page=100",
        token,
    )
    has_thank_you = any(
        comment.get("body") == THANK_YOU
        and comment.get("user", {}).get("login") == "github-actions[bot]"
        for comment in comments
    )
    if not has_thank_you:
        api_request(
            f"/repos/{repository}/issues/{issue_number}/comments",
            token,
            method="POST",
            data={"body": THANK_YOU},
        )
    api_request(
        f"/repos/{repository}/issues/{issue_number}",
        token,
        method="PATCH",
        data={"state": "closed", "state_reason": "completed"},
    )


def get_public_repositories(owner: str, token: str) -> list[dict]:
    repositories = []
    page = 1
    while True:
        query = urlencode({"type": "owner", "per_page": 100, "page": page})
        batch = api_request(f"/users/{owner}/repos?{query}", token)
        if not batch:
            return repositories
        repositories.extend(batch)
        if len(batch) < 100:
            return repositories
        page += 1


def get_stats(owner: str, token: str) -> tuple[int, int, str, str]:
    year = dt.datetime.now(dt.timezone.utc).year
    query = urlencode(
        {
            "q": f"author:{owner} committer-date:{year}-01-01..{year}-12-31",
            "per_page": 1,
        }
    )
    commit_result = api_request(f"/search/commits?{query}", token)
    commits = commit_result["total_count"]

    repositories = get_public_repositories(owner, token)
    stars = sum(repo.get("stargazers_count", 0) for repo in repositories)
    latest = None
    for repo in repositories:
        release = api_request(
            f"/repos/{repo['full_name']}/releases/latest",
            token,
            allow_not_found=True,
        )
        if release:
            published_at = release.get("published_at") or release.get("created_at") or ""
            if latest is None or published_at > latest[0]:
                latest = (published_at, repo["name"], release.get("tag_name", ""))
    release_label = (
        sanitize_message(f"{latest[1]}: {latest[2]}") if latest else "none"
    )
    return year, commits, stars, release_label


def update_stats() -> None:
    token, _, owner = github_context()
    year, commits, stars, latest_release = get_stats(owner, token)
    text, newline = read_text_preserving_newlines(README)
    content = newline.join(
        [
            f"- Commits in {year}: `{commits}`",
            f"- Total public stars: `{stars}`",
            f"- Latest public release: `{latest_release}`",
        ]
    )
    save_readme(replace_section(text, STATS_START, STATS_END, content, newline))


def main() -> None:
    if len(sys.argv) != 2 or sys.argv[1] not in {
        "guestbook",
        "finalize-guestbook",
        "stats",
    }:
        raise SystemExit(
            "Usage: update_profile.py {guestbook|finalize-guestbook|stats}"
        )
    command = sys.argv[1]
    if command == "guestbook":
        update_guestbook()
    elif command == "finalize-guestbook":
        finalize_guestbook()
    else:
        update_stats()


if __name__ == "__main__":
    main()
