"""Step 1 of the weekly update: download has.hr's raw files into data/.

  download_all()      season tables -> data/tablice_sezone/<year>/<file>
  fetch_season()      one season, only the files has.hr changed since the
                      last run (If-Modified-Since + sha256; the weekly run)
  download_clubs()    club directory -> data/tablice_sezone/klubovi/page_N.html
  download_records()  national record lists -> data/tablice_sezone/rekordi/
                      (only for tools/check_records.py, not the weekly run)

File names changed over the years (.txt/.htm/.html, different prefixes), so
season tables are found by reading the links on has.hr's index page rather
than by building names.

Run: python -m pipeline.downloader                   every season + clubs
     python -m pipeline.downloader --current-season  this year only + clubs
                                                     (the weekly workflow)
"""
import hashlib
import os
import re
import time
from datetime import date
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.has.hr/index.php/statistika/tablice-sezone"
SITE_ROOT = "https://www.has.hr"
OUTPUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "tablice_sezone")
HEADERS = {"User-Agent": "Mozilla/5.0"}

CLUBS_URL = "https://www.has.hr/index.php/klubovi"
CLUBS_OUTPUT_DIR = os.path.join(OUTPUT_DIR, "klubovi")
CLUBS_MAX_PAGES = 30  # safety cap; real site has ~8 pages as of 2026

# has.hr's national record lists, one page per age group, sex and
# outdoor/indoor ("d" = dvorana): rekordi_ssm.html ... rekordi_mdwd.html.
RECORDS_URL = "https://www.has.hr/images/stories/HAS/rekordi/rekordi_{}.html"
RECORDS_OUTPUT_DIR = os.path.join(OUTPUT_DIR, "rekordi")
RECORD_PAGES = [f"{group}{sex}{indoor}" for group in ("ss", "ms", "jj", "mj", "dd", "md")
                for sex in "mw" for indoor in ("", "d")]

# has.hr keeps appending to the current season's files under the same name,
# so those are downloaded again every run; older years are skipped if present.
CURRENT_YEAR = date.today().year
FORCE_REFRESH_YEARS = {CURRENT_YEAR}


def get_table_links():
    """Every season-table URL linked from has.hr's index page, deduplicated,
    in page order."""
    resp = requests.get(BASE_URL, headers=HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.text, "html.parser")

    links = []
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if "/tabsez/" in href:
            links.append(urljoin(SITE_ROOT, href)) # type: ignore

    # Deduplicate, keeping page order.
    seen = set()
    unique_links = []
    for link in links:
        if link not in seen:
            seen.add(link)
            unique_links.append(link)
    return unique_links


def download_all(current_season_only=False):
    """Downloads every season table into data/tablice_sezone/<year>/. Files
    already on disk are skipped, except the current year's.

    current_season_only: only this calendar year's files. Past seasons never
    change, and the weekly run on GitHub starts with no data/ folder, so
    without this it would fetch all 25 seasons every week for nothing."""
    links = get_table_links()
    if current_season_only:
        links = [l for l in links if f"/tabsez/{CURRENT_YEAR}/" in l]
    print(f"Found {len(links)} season table files"
          f"{f' for {CURRENT_YEAR}' if current_season_only else ''}.")

    for i, url in enumerate(links, 1):
        match = re.search(r"/tabsez/(\d{4})/([^/]+)$", url)
        if not match:
            print(f"  skip (unexpected url): {url}")
            continue  # skip straight to the next loop iteration
        year, filename = match.groups()

        year_dir = os.path.join(OUTPUT_DIR, year)
        os.makedirs(year_dir, exist_ok=True)
        dest_path = os.path.join(year_dir, filename)

        if os.path.exists(dest_path) and int(year) not in FORCE_REFRESH_YEARS:
            print(f"[{i}/{len(links)}] already have {year}/{filename}")
            continue

        # One failed file shouldn't stop the run; it's retried next week.
        try:
            resp = requests.get(url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"[{i}/{len(links)}] FAILED {url}: {e}")
            continue

        # Raw bytes: the files are cp1250 and parse_tables decodes them.
        with open(dest_path, "wb") as f:
            f.write(resp.content)
        print(f"[{i}/{len(links)}] saved {year}/{filename}")

        time.sleep(0.2)  # be polite to the server


def season_links(year):
    """{file name: URL} of one season's tables on has.hr's index page."""
    links = {}
    for url in get_table_links():
        match = re.search(r"/tabsez/(\d{4})/([^/]+)$", url)
        if match and int(match.group(1)) == year:
            links[match.group(2)] = url
    return links


def fetch_season(year, known, names=None, conditional=True):
    """Fetches one season's tables, downloading only what has.hr changed.

    known: {file name: {"sha256": ..., "last_modified": ...}} from the last
    successful run (weekly_update keeps it in the database). Each file is
    requested with If-Modified-Since its stored Last-Modified date, so an
    unchanged file costs one request with no body (304). A file that does
    come back is saved and compared by sha256, so a touched-but-identical
    file doesn't count as changed.

    names: only these files (default: every file of the season).
    conditional=False: download every file in full (--force, or to fetch a
    changed file's twin).

    Returns (fingerprint, changed, saved): the new {file name: {...}} for
    every requested file, the names whose content changed (or are new), and
    the names now saved on disk."""
    links = season_links(year)
    if names is not None:
        links = {n: u for n, u in links.items() if n in names}
    year_dir = os.path.join(OUTPUT_DIR, str(year))
    os.makedirs(year_dir, exist_ok=True)
    fingerprint, changed, saved = {}, set(), set()
    for name, url in links.items():
        old = known.get(name) or {}
        headers = dict(HEADERS)
        if conditional and old.get("last_modified"):
            headers["If-Modified-Since"] = old["last_modified"]
        try:
            resp = requests.get(url, headers=headers, timeout=30)
            if resp.status_code != 304:
                resp.raise_for_status()
        except requests.RequestException as e:
            # Not in the new fingerprint, so it's compared again next run.
            print(f"  FAILED {year}/{name}: {e}")
            continue
        if resp.status_code == 304:
            fingerprint[name] = old
            print(f"  unchanged {year}/{name} (304)")
            continue
        # Raw bytes: the files are cp1250 and parse_tables decodes them.
        with open(os.path.join(year_dir, name), "wb") as f:
            f.write(resp.content)
        saved.add(name)
        sha = hashlib.sha256(resp.content).hexdigest()
        fingerprint[name] = {"sha256": sha, "last_modified": resp.headers.get("Last-Modified")}
        if sha != old.get("sha256"):
            changed.add(name)
        print(f"  {'changed' if name in changed else 'same content'} {year}/{name}")
        time.sleep(0.2)  # be polite to the server
    return fingerprint, changed, saved


def download_clubs():
    """Downloads every page of has.hr's club directory (code, name, city).
    Only a few pages, so always fetched in full."""
    os.makedirs(CLUBS_OUTPUT_DIR, exist_ok=True)
    page = 1
    saved = 0
    while page <= CLUBS_MAX_PAGES:
        # Page 1 has no number in its URL.
        url = CLUBS_URL if page == 1 else f"{CLUBS_URL}/{page}"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"clubs page {page} FAILED {url}: {e}")
            break

        soup = BeautifulSoup(resp.text, "html.parser")
        # Past the last page has.hr serves an empty page, not a 404.
        if not soup.find("h2", class_="uk-h3"):
            print(f"clubs page {page}: no club entries, stopping.")
            break

        dest_path = os.path.join(CLUBS_OUTPUT_DIR, f"page_{page}.html")
        with open(dest_path, "wb") as f:
            f.write(resp.content)
        saved += 1
        print(f"saved klubovi/page_{page}.html")
        page += 1
        time.sleep(0.2)  # be polite to the server

    print(f"Saved {saved} club directory pages.")


def download_records():
    """Downloads has.hr's 24 national record lists (RECORD_PAGES) for
    tools/check_records.py. Not part of the weekly update: the database is
    built from the season tables only."""
    os.makedirs(RECORDS_OUTPUT_DIR, exist_ok=True)
    for page in RECORD_PAGES:
        url = RECORDS_URL.format(page)
        try:
            resp = requests.get(url, headers=HEADERS, timeout=30)
            resp.raise_for_status()
        except requests.RequestException as e:
            print(f"records {page} FAILED {url}: {e}")
            continue
        with open(os.path.join(RECORDS_OUTPUT_DIR, f"rekordi_{page}.html"), "wb") as f:
            f.write(resp.content)
        print(f"saved rekordi/rekordi_{page}.html")
        time.sleep(0.2)  # be polite to the server


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Download has.hr season tables and the club directory.")
    parser.add_argument("--current-season", action="store_true",
                        help=f"only this calendar year's season tables ({CURRENT_YEAR})")
    args = parser.parse_args()
    download_all(current_season_only=args.current_season)
    download_clubs()
