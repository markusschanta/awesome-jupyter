"""Build the website from README.md.

Usage: python3 site/build.py [--data repos.json] [--out _site]

GitHub stars and the date of the last commit are loaded from the GitHub API if
GITHUB_TOKEN is set, or from the file given with --data. Without them, these
columns stay empty. Uses only the Python standard library.
"""

import argparse
import base64
import html
import json
import os
import re
import urllib.request
from datetime import date
from pathlib import Path

SITE = Path(__file__).parent
ROOT = SITE.parent
API = os.environ.get("GITHUB_GRAPHQL_URL", "https://api.github.com/graphql")

# The sponsor shown below the search. None hides the block. Example:
# {"name": "Example", "url": "https://example.com", "text": "What it does."}
SPONSOR = None

LINK = re.compile(r"\[([^\]]+)\]\((https?://[^)\s]+)\)")
REPO = re.compile(r"https?://github\.com/([\w.-]+)/([\w.-]+)")
NOT_A_REPO = {"topics", "search", "orgs", "marketplace"}


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def inline(text):
    """Convert the Markdown used in descriptions (links and code) to HTML."""
    parts, position = [], 0
    for match in LINK.finditer(text):
        parts.append(code(text[position : match.start()]))
        parts.append(f'<a href="{html.escape(match[2])}">{code(match[1])}</a>')
        position = match.end()
    return "".join(parts) + code(text[position:])


def code(text):
    return re.sub(r"(`+)(.+?)\1", r"<code>\2</code>", html.escape(text))


def read_sections(readme):
    """Return [(title, [entry, ...]), ...] for all sections with entries."""
    readme = re.sub(r"<!--.*?-->", "", readme, flags=re.S)
    # Join entries that continue on the next line.
    readme = re.sub(r"(?m)^(- .+)\n(?=[^\s\-#<])", r"\1 ", readme)
    sections = []
    for block in re.split(r"(?m)^## ", readme)[1:]:
        title, _, body = block.partition("\n")
        entries = [read_entry(line[2:]) for line in body.splitlines() if line.startswith("- ")]
        if entries and title.strip() != "Contents":
            sections.append((title.strip(), entries))
    return sections


def read_entry(line):
    link = LINK.match(line)
    if link:
        name, url = link[1], link[2]
        rest = line[link.end() :].strip()
    else:  # such as "Reddit - Subreddits: [r/IPython](…), [r/Jupyter](…)"
        name, _, rest = line.partition(" - ")
        url = None
    highlight = rest.startswith("⭐")
    rest = re.sub(r"^(⭐\s*)?(-\s+)?", "", rest).strip()
    repo = REPO.match(url or "")
    is_repo = repo and repo[1] not in NOT_A_REPO and "/wiki" not in url
    return {
        "name": name.strip(),
        "url": url,
        "description": rest,
        "highlight": highlight,
        "repo": f"{repo[1]}/{repo[2].removesuffix('.git')}" if is_repo else None,
    }


def load_repos(names, token):
    """Return {repo: {"stars": …, "updated": …}}, using one request per 50 repos."""
    result = {}
    for start in range(0, len(names), 50):
        batch = names[start : start + 50]
        fields = " ".join(
            f"r{i}: repository(owner: {json.dumps(owner)}, name: {json.dumps(name)}) "
            "{ stargazerCount defaultBranchRef { target { ... on Commit { committedDate } } } }"
            for i, (owner, name) in enumerate(n.split("/") for n in batch)
        )
        request = urllib.request.Request(
            API,
            data=json.dumps({"query": f"query {{ {fields} }}"}).encode(),
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            data = json.load(response).get("data") or {}
        for i, name in enumerate(batch):
            info = data.get(f"r{i}")
            if info:
                branch = info["defaultBranchRef"] or {}
                result[name] = {
                    "stars": info["stargazerCount"],
                    "updated": branch.get("target", {}).get("committedDate", "")[:10],
                }
    return result


def short(number):
    if number < 1000:
        return str(number)
    if number < 9950:
        return f"{number / 1000:.1f}k"
    return f"{number / 1000:.0f}k"


def render_entry(entry, section, position, repos):
    info = repos.get(entry["repo"]) or {}
    name = html.escape(entry["name"]).replace("_", "_<wbr>")  # long names may wrap here
    if entry["url"]:
        name = f'<a href="{html.escape(entry["url"])}">{name}</a>'
    if entry["highlight"]:
        label = "Good place to start"
        name += f' <span class="star" role="img" aria-label="{label}" title="{label}">★</span>'
    stars = updated = ""
    if "stars" in info:
        unit = "star" if info["stars"] == 1 else "stars"
        stars = f'{short(info["stars"])}<span class="unit"> {unit}</span>'
    if info.get("updated"):
        day = date.fromisoformat(info["updated"])
        updated = (
            f'<span class="unit">last commit </span><time datetime="{day}">{day:%b %Y}</time>'
        )
    return (
        f'<li data-i="{position}" data-stars="{info.get("stars", -1)}" '
        f'data-updated="{info.get("updated", "")}"{" data-pick" if entry["highlight"] else ""} '
        f'data-section="{html.escape(section)}">'
        f'<span class="name">{name}</span>'
        f'<span class="text">{inline(entry["description"])}</span>'
        f'<span class="stars">{stars}</span><span class="updated">{updated}</span></li>'
    )


def render(sections, repos):
    navigation, content, position = [], [], 0
    for title, entries in sections:
        anchor = slug(title)
        navigation.append(
            f'<li><a href="#{anchor}">{html.escape(title)}</a> <span>{len(entries)}</span></li>'
        )
        rows = []
        for entry in entries:
            rows.append(render_entry(entry, title, position, repos))
            position += 1
        content.append(
            f'<section id="{anchor}"><h2>{html.escape(title)}</h2>\n<ul class="rows">\n'
            + "\n".join(rows)
            + "\n</ul></section>"
        )
    sponsor = ""
    if SPONSOR:
        name, url, text = (html.escape(SPONSOR[key]) for key in ("name", "url", "text"))
        sponsor = (
            f'<aside class="sponsor">Sponsored by <a rel="sponsored" href="{url}">{name}</a>. '
            f"{text}</aside>"
        )
    values = {
        "NAVIGATION": "\n".join(navigation),
        "CONTENT": "\n".join(content),
        "COUNT": str(position),
        "CATEGORIES": str(len(sections)),
        "SPONSOR": sponsor,
        "DATE": f"{date.today():%B} {date.today().day}, {date.today().year}",
    }
    font = SITE / "fonts" / "atkinson-hyperlegible-next-latin-wght-normal.woff2"
    values["FONT"] = base64.b64encode(font.read_bytes()).decode()
    page = (SITE / "template.html").read_text(encoding="utf-8")
    page = re.sub(r"\{\{(\w+)\}\}", lambda match: values[match[1]], page)
    # Links to other websites open in a new tab.
    return re.sub(r'<a (?=[^>]*href="http)', '<a target="_blank" ', page)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path)
    parser.add_argument("--out", type=Path, default=ROOT / "_site")
    options = parser.parse_args()

    sections = read_sections((ROOT / "README.md").read_text(encoding="utf-8"))
    names = sorted({e["repo"] for _, entries in sections for e in entries if e["repo"]})
    repos = {}
    if options.data:
        repos = json.loads(options.data.read_text(encoding="utf-8"))
    elif os.environ.get("GITHUB_TOKEN"):
        repos = load_repos(names, os.environ["GITHUB_TOKEN"])
    page = render(sections, repos)

    options.out.mkdir(parents=True, exist_ok=True)
    (options.out / "index.html").write_text(page, encoding="utf-8")
    found = sum(name in repos for name in names)
    print(f"Built {sum(len(e) for _, e in sections)} entries, data for {found} of {len(names)} repos")


if __name__ == "__main__":
    main()
