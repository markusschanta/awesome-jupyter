"""Check all entries in README.md and report problems in a GitHub issue.

Finds archived, moved, missing and stale GitHub projects as well as dead links.
Nothing is changed in the list itself. Uses only the Python standard library.
"""

import json
import os
import re
import socket
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ISSUE_TITLE = "Health check: entries to review"
STALE_AFTER = timedelta(days=3 * 365)

# Older projects that still work with current versions of Jupyter and that
# nothing else on the list replaces. They are not reported as stale.
KEEP = {
    "callgraph",
    "ipycytoscape",
    "IPythonBlocks",
    "jupyterlab-executor",
    "jupyterlab-notifications",
    "jupyterlab-tensorboard-pro",
    "lolviz",
    "pythreejs",
    "theme-darcula",
}

# Tutorials are only removed if they are outdated, not because of their age.
NO_AGE_LIMIT = {"Articles/Guides/Tutorials", "Official Resources and Documentation"}

API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "markusschanta/awesome-jupyter")
TOKEN = os.environ["GITHUB_TOKEN"]

REPO_URL = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+)(/[^#]*)?")
NOT_A_REPO = {"topics", "search", "orgs", "marketplace"}


def api(path, method="GET", data=None):
    request = urllib.request.Request(
        API + path,
        method=method,
        data=json.dumps(data).encode() if data is not None else None,
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {TOKEN}",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def read_entries(readme):
    """Return (section, entry name, link text, url) for all links in entries."""
    entries, section = [], None
    for line in readme.splitlines():
        if line.startswith("## "):
            section = line[3:].strip()
        elif line.startswith("- ") and section != "Contents":
            links = re.findall(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", line)
            for text, url in links:
                entries.append((section, links[0][0], text, url))
    return entries


def check_repo(section, name, owner, repo):
    try:
        info = api(f"/repos/{owner}/{repo}")
        if info["full_name"].lower() != f"{owner}/{repo}".lower():
            yield "Moved", f"now at {info['html_url']}"
        if info["archived"]:
            yield "Archived", "archived by its owner"
        elif name not in KEEP and section not in NO_AGE_LIMIT:
            commits = api(f"/repos/{info['full_name']}/commits?per_page=1")
            date = commits[0]["commit"]["committer"]["date"]
            age = datetime.now(timezone.utc) - datetime.fromisoformat(
                date.replace("Z", "+00:00")
            )
            if age > STALE_AFTER:
                yield "No commit for three years", f"last commit on {date[:10]}"
    except urllib.error.HTTPError as error:
        if error.code in (404, 451):
            yield "Not available", "repository not found"
        else:
            yield "Could not be checked", f"GitHub API returned {error.code}"
    except Exception as error:
        yield "Could not be checked", type(error).__name__


def check_link(url):
    request = urllib.request.Request(
        url, headers={"User-Agent": "Mozilla/5.0 (awesome-jupyter health check)"}
    )
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(request, timeout=30):
                return
        except urllib.error.HTTPError as error:
            if error.code in (404, 410):
                yield "Not available", f"page returns {error.code}"
                return
            problem = f"page returns {error.code}"
        except Exception as error:
            reason = getattr(error, "reason", None)
            problem = str(reason or type(error).__name__)
            if attempt == 2 and getattr(reason, "errno", None) == socket.EAI_NONAME:
                yield "Not available", "domain does not exist"
                return
    # Many sites block automated requests, so this doesn't mean the link is dead.
    yield "Could not be checked", problem


def check(entry):
    section, name, text, url = entry
    match = REPO_URL.match(url)
    is_repo = match and match[1] not in NOT_A_REPO
    problems = []
    if is_repo:
        repo = match[2].removesuffix(".git")
        problems += check_repo(section, name, match[1], repo)
    if not is_repo or (match[3] or "/") != "/":
        problems += check_link(url)
    return [(kind, section, text, url, detail) for kind, detail in problems]


def build_report(problems, total):
    kinds = [
        "Not available",
        "Archived",
        "Moved",
        "No commit for three years",
        "Could not be checked",
    ]
    today = datetime.now(timezone.utc).date()
    lines = [
        f"Checked {total} links on {today}. "
        f"The [removal rules](https://github.com/{REPOSITORY}/blob/master/"
        "CONTRIBUTING.md#what-gets-removed) "
        "explain which entries should go.",
    ]
    for kind in kinds:
        found = [p for p in problems if p[0] == kind]
        if not found:
            continue
        lines += ["", f"### {kind} ({len(found)})", ""]
        if kind == "Could not be checked":
            lines += ["These links may still work. Please open them yourself.", ""]
        box = "- " if kind == "Could not be checked" else "- [ ] "
        lines += [
            f"{box}[{text}]({url}) ({section}): {detail}"
            for _, section, text, url, detail in found
        ]
    return "\n".join(lines) + "\n"


def update_issue(report, needs_review):
    issues = api(f"/repos/{REPOSITORY}/issues?state=open&per_page=100")
    existing = next(
        (
            issue
            for issue in issues
            if issue["title"] == ISSUE_TITLE
            and issue["user"]["login"] == "github-actions[bot]"
        ),
        None,
    )
    if existing:
        path = f"/repos/{REPOSITORY}/issues/{existing['number']}"
        data = {"body": report}
        if not needs_review:
            data["state"] = "closed"
        api(path, "PATCH", data)
    elif needs_review:
        data = {"title": ISSUE_TITLE, "body": report}
        api(f"/repos/{REPOSITORY}/issues", "POST", data)


def main():
    with open("README.md", encoding="utf-8") as file:
        entries = read_entries(file.read())
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = pool.map(check, entries)
    problems = [problem for result in results for problem in result]
    report = build_report(problems, len(entries))
    print(report)
    if "GITHUB_STEP_SUMMARY" in os.environ:
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as file:
            file.write(report)
    # Links that could not be checked are listed, but are no reason for an issue.
    needs_review = any(kind != "Could not be checked" for kind, *_ in problems)
    update_issue(report, needs_review)


if __name__ == "__main__":
    main()
