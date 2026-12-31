"""Read API over the athletics database (FastAPI), plus a small /admin area.

Run locally:  uvicorn app.api:app --reload
Deployed on Railway by the Dockerfile. The database is Postgres when
DATABASE_URL is set, otherwise data/athletics.db (see app/db.py).
ATHLETICS_SCHEMA=test_build points it at `build_db --test`'s fixture data.

Sections, top to bottom:
  helpers, response cache, event ordering
  /seasons, /visibility, /athletes/list, /clubs/list   site-wide lists
  /admin/*                                              club visibility; local testing only
  /athletes/...                                         search, career, one season
  /clubs/{club}/statistics                              WA-points ranking
  /clubs/{club}/records                                 club records (has.hr rules)

Every endpoint opens its own connection and closes it in `finally`.
"""
import hashlib
import os
import re
from collections import OrderedDict, defaultdict
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel

from app import auth
from app import db
from app.record_events import RECORD_EVENTS

# "public" = the real data; "test_build" = build_db.py --test's fixtures.
ATHLETICS_SCHEMA = os.environ.get('ATHLETICS_SCHEMA', 'public')

# The admin area (/admin/* and the ?club= preview) only exists with
# ADMIN_ENABLED=1, which is set for local testing and never in production.
# Production's shown clubs are set in the database (club.is_public; see
# wiki/operations.md).
ADMIN_ENABLED = os.environ.get('ADMIN_ENABLED') == '1'

app = FastAPI(title="Athletics Export API")
# Public data, so any origin may call it. POST/PATCH are only for /admin/*.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "PATCH"] if ADMIN_ENABLED else ["GET"],
    allow_headers=["*"],
)
# JSON compresses ~10x (club records: ~160 KB -> ~15 KB).
app.add_middleware(GZipMiddleware, minimum_size=1000)


def require_admin(authorization: str = Header(default=None)):
    """FastAPI dependency: raises 401 unless the request carries a valid
    'Authorization: Bearer <token>' header (see auth.issue_token/verify_token).
    Used via `Depends(require_admin)` on every /admin/* route below except
    /admin/login itself."""
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "missing or malformed Authorization header")
    token = authorization.removeprefix("Bearer ")
    if not auth.verify_token(token):
        raise HTTPException(401, "invalid or expired admin token")


@app.get("/health")
def health():
    """Used by Railway's health check -- a real round trip to Postgres
    (not just "did the process start"), since that's the failure mode that
    actually matters for this API."""
    try:
        conn = get_conn()
        try:
            conn.execute('SELECT 1')
            return {"status": "ok", "schema": ATHLETICS_SCHEMA}
        finally:
            conn.close()
    except Exception as e:
        return {"status": "error", "schema": ATHLETICS_SCHEMA, "detail": str(e)}


def get_conn():
    """New connection per request; rows come back as dicts."""
    return db.connect(ATHLETICS_SCHEMA, dict_rows=True)


def get_club_id(conn, short_name: str) -> int:
    """Looks up a club's numeric id from its short code (e.g. "AGR"). Raises
    an HTTP 404 error (via FastAPI's exception handling) if the code doesn't
    exist, instead of returning None and making every caller check for it."""
    row = conn.execute('SELECT id FROM club WHERE short_name = ?', (short_name,)).fetchone()
    if row is None:
        raise HTTPException(404, f"unknown club '{short_name}'")
    return row['id']


def resolve_season_year(conn, year: Optional[int]) -> Optional[int]:
    """Turns a season YEAR (e.g. 2026, what URLs use) into the internal
    season.id (what foreign keys use). Passing None through unchanged lets
    callers use this for "no year filter was given" without a separate
    branch at every call site."""
    if year is None:
        return None
    row = conn.execute('SELECT id FROM season WHERE year = ?', (year,)).fetchone()
    if row is None:
        raise HTTPException(404, f"no season for year {year}")
    return row['id']


# --- Response cache ----------------------------------------------------------
# The data only changes when the weekly build runs (it stamps
# build_info.data_version) or when this code is redeployed, so expensive
# responses (club records) are kept in memory per version, and browsers may
# cache a response fetched with ?v=<current version> for good.

# Changes with every deploy that touches the API code or the record events.
_CODE_VERSION = hashlib.sha1(
    Path(__file__).read_bytes() + (Path(__file__).parent / "record_events.py").read_bytes()
).hexdigest()[:8]
_CACHE_SIZE = 256
_cache = OrderedDict()  # key -> (version, value), least recently used first


def data_version(conn):
    """Current data version: the last build's stamp plus the code version."""
    stamp = None
    if conn.table_exists("build_info"):
        row = conn.execute("SELECT value FROM build_info WHERE key = 'data_version'").fetchone()
        stamp = row["value"] if row else None
    return f"{stamp or 'unknown'}-{_CODE_VERSION}"


def cached(key, version, compute):
    """compute()'s result, reused until the data version changes."""
    hit = _cache.get(key)
    if hit and hit[0] == version:
        _cache.move_to_end(key)
        return hit[1]
    value = compute()
    _cache[key] = (version, value)
    _cache.move_to_end(key)
    while len(_cache) > _CACHE_SIZE:
        _cache.popitem(last=False)
    return value


def browser_cacheable(response, requested_version, version):
    """Lets the browser keep a response requested with the current version
    (?v=...) for good: a new version means a new URL. Otherwise no caching."""
    if requested_version == version:
        response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
    else:
        response.headers["Cache-Control"] = "no-cache"


@app.get("/version")
def version():
    """The current data version; the site adds it to cacheable requests."""
    conn = get_conn()
    try:
        return {"version": data_version(conn)}
    finally:
        conn.close()


# Event order as has.hr's season tables print it: running by distance, walks,
# hurdles, steeplechase, jumps, throws, combined events, relays.
# NOTE: discipline_sort_key isn't called by any endpoint right now; the site
# sorts with its copy in docs/js/discipline-order.js. Keep the two in step.
_CATEGORY_RUNNING, _CATEGORY_WALK, _CATEGORY_HURDLE, _CATEGORY_STEEPLE, \
    _CATEGORY_JUMP, _CATEGORY_THROW, _CATEGORY_COMBINED, _CATEGORY_RELAY = range(8)

_JUMP_ORDER = {"Dalj": 0, "Vis": 1, "Troskok": 2, "Motka": 3}
_THROW_ORDER = {"Kugla": 0, "Disk": 1, "Koplje": 2, "Kladivo": 3, "Vortex": 4, "Loptica": 5}
_COMBINED_ORDER = {
    "Troboj": 0, "Četveroboj": 1, "Petoboj": 2, "Šestoboj": 3,
    "Sedmoboj": 4, "Osmoboj": 5, "Desetoboj": 6,
}
_RELAY_ORDER = {"4x60m": 0, "4x100m": 1, "4x200m": 2, "4x300m": 3, "4x400m": 4, "4x800m": 5}

_WEIGHT_RE = re.compile(r"([\d,.]+)\s*(kg|g)\b", re.IGNORECASE)


def _implement_weight_kg(name: str) -> float:
    """Throw implement weight in kg, however it's written ("(4 kg)" or
    "(600 g)", or even without parentheses like "Loptica 200 g") -- so
    weight variants of the same implement still sort lightest-to-heaviest
    instead of all collapsing to the same spot."""
    match = _WEIGHT_RE.search(name)
    if not match:
        return 0.0
    value = float(match.group(1).replace(",", "."))
    return value / 1000 if match.group(2).lower() == "g" else value


def _distance_key(name: str) -> float:
    """Best-effort distance in metres for a running/walk/hurdle/steeplechase
    discipline name, so those sort by actual distance instead of as text.
    Handles the named ones (Milja/"2 milje", Polumaraton, Maraton) and
    hour-based ultra time-trials ("24 sata") specially, since those don't
    start with a metre count the way "100m" or "10 km (cesta)" do.
    Unrecognised names sort last within their category rather than raising."""
    lower = name.lower()
    if "milj" in lower:  # "Milja" (1 mile) or "2 milje" (2 miles)
        num_match = re.match(r"(\d+)", name)
        return (int(num_match.group(1)) if num_match else 1) * 1609
    if "polumaraton" in lower:  # check before "maraton" -- it's a substring of this
        return 21097
    if "maraton" in lower:
        return 42195
    if lower.startswith("1 sat"):  # has.hr places this between Maraton and 50 km specifically
        return 45000
    if re.search(r"\bsat", lower):  # "6 sati" / "12 sati" / "24 sata" -- after 50km/100km
        hour_match = re.match(r"(\d+)", name)
        hours = int(hour_match.group(1)) if hour_match else 1
        return 1_000_000 + hours  # always after every real distance event
    km_match = re.match(r"(\d+(?:[.,]\d+)?)\s*km", lower)
    if km_match:
        return float(km_match.group(1).replace(",", ".")) * 1000
    m_match = re.match(r"(\d+)", name)
    if m_match:
        return int(m_match.group(1))
    return float("inf")


def discipline_sort_key(name: str):
    """Sort key reproducing has.hr's event program order (see the constants
    above) instead of plain alphabetical order. `base_word` is the first
    word of `name` with any trailing "(...)" qualifier -- implement weight,
    hurdle height, zone rule -- stripped first, so e.g. "Kugla (4 kg)" and
    the malformed "Loptica 200 g" (no parentheses) still match their plain
    "Kugla"/"Loptica" dict entry."""
    lower = name.lower()
    base_word = re.sub(r"\s*\([^)]*\)\s*$", "", name).strip().split(" ")[0]

    if base_word in _COMBINED_ORDER:
        return (_CATEGORY_COMBINED, _COMBINED_ORDER[base_word], 0, name)
    if base_word in _JUMP_ORDER:
        return (_CATEGORY_JUMP, _JUMP_ORDER[base_word], 1 if "zona" in lower else 0, name)
    if base_word in _THROW_ORDER:
        return (_CATEGORY_THROW, _THROW_ORDER[base_word], _implement_weight_kg(name), name)
    # Relays: "4x100m"-style and dash-separated medley legs ("100-200-300-400m"),
    # plus anything explicitly named a "štafeta" (relay).
    if re.match(r"^\d+(x\d+|-\d+)+", lower) or "štafeta" in lower or "stafeta" in lower:
        return (_CATEGORY_RELAY, _RELAY_ORDER.get(base_word, 99), 0, name)
    if "zapreke" in lower or "zapr." in lower:
        return (_CATEGORY_STEEPLE, _distance_key(name), 0, name)
    if "prepone" in lower:
        return (_CATEGORY_HURDLE, _distance_key(name), 0, name)
    if "hodanje" in lower:
        return (_CATEGORY_WALK, _distance_key(name), 0, name)
    return (_CATEGORY_RUNNING, _distance_key(name), 0, name)


@app.get("/seasons")
def list_seasons():
    conn = get_conn()
    try:
        rows = conn.execute('SELECT year FROM season ORDER BY year DESC').fetchall()
        return [row['year'] for row in rows]
    finally:
        conn.close()


def _all_clubs_public(conn):
    return conn.execute("SELECT 1 FROM club WHERE is_public = false LIMIT 1").fetchone() is None


# Optional ?club= on the list endpoints: shows the site as if it were locked
# to that one club, for this request only -- the admin page's "Preview"
# sets a browser cookie that docs/js/data-cache.js turns into this param.
# Ignored unless ADMIN_ENABLED.
PREVIEW_CLUB = Query(None, description="local testing only: preview the site as if only this club were public")


def _shown_clubs_condition(conn, club):
    """SQL condition (on table alias c) + params for the clubs the site
    shows: club.is_public, or just `club` when previewing (testing only)."""
    if club and ADMIN_ENABLED:
        return "c.id = ?", (get_club_id(conn, club),)
    return "c.is_public = true", ()


@app.get("/visibility")
def visibility(club: Optional[str] = PREVIEW_CLUB):
    """A short fingerprint of which clubs are shown. The site's cached
    athlete/club lists (docs/js/data-cache.js) refetch when it changes, so
    an admin switch or preview shows up immediately instead of after the
    24h cache."""
    conn = get_conn()
    try:
        condition, params = _shown_clubs_condition(conn, club)
        ids = [row["id"] for row in conn.execute(
            f"SELECT c.id FROM club c WHERE {condition} ORDER BY c.id", params
        ).fetchall()]
        return {"version": hashlib.sha1(",".join(map(str, ids)).encode()).hexdigest()[:12]}
    finally:
        conn.close()


@app.get("/athletes/list")
def list_athletes(club: Optional[str] = PREVIEW_CLUB):
    """Full id/label list for client-side autocomplete (fetched once, filtered
    in the browser) rather than a live per-keystroke search endpoint."""
    conn = get_conn()
    try:
        if not club and _all_clubs_public(conn):
            rows = conn.execute('SELECT id, name, birth_year FROM athlete ORDER BY name').fetchall()
        else:
            # Locked to specific club(s): only athletes whose latest club
            # (their most recent season) is one of them. Someone who moved on
            # isn't listed, but their marks for the club still count in its
            # records and statistics (those go by the club each season).
            condition, params = _shown_clubs_condition(conn, club)
            rows = conn.execute(f"""
                SELECT a.id, a.name, a.birth_year FROM athlete a
                JOIN clubathlete ca ON ca.athlete_id = a.id
                JOIN season s ON s.id = ca.season_id
                JOIN club c ON c.id = ca.club_id
                WHERE {condition}
                  AND s.year = (SELECT MAX(s2.year) FROM clubathlete ca2
                                JOIN season s2 ON s2.id = ca2.season_id
                                WHERE ca2.athlete_id = a.id)
                ORDER BY a.name
            """, params).fetchall()
        return [
            {
                "id": row["id"],
                "name": row["name"],
                "label": f"{row['name']} ({row['birth_year']})" if row["birth_year"] else row["name"],
            }
            for row in rows
        ]
    finally:
        conn.close()


@app.get("/clubs/list")
def list_clubs(club: Optional[str] = PREVIEW_CLUB):
    """Full club list for client-side autocomplete, same rationale as /athletes/list.
    Only clubs an admin has left is_public=true show up here -- a club set to
    private still works fine for every other endpoint (statistics/records
    stay queryable by short_name), it just won't appear in this searchable
    list, so it's hidden from casual browsing rather than hidden from the
    data layer."""
    conn = get_conn()
    try:
        condition, params = _shown_clubs_condition(conn, club)
        rows = conn.execute(
            f"SELECT c.short_name, c.name, c.city FROM club c "
            f"WHERE c.short_name != 'IND' AND {condition} ORDER BY c.name",
            params,
        ).fetchall()
        return [
            {
                "short_name": row["short_name"],
                "name": row["name"] or row["short_name"],
                "label": f"{row['name']} ({row['short_name']})" if row["name"] else row["short_name"],
            }
            for row in rows
        ]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Admin (local testing only): one password-protected account (auth.py) that
# switches which clubs are public. These routes are only added to the app
# when ADMIN_ENABLED (see the include_router call after them).
# ---------------------------------------------------------------------------

admin = APIRouter(prefix="/admin")

class LoginRequest(BaseModel):
    password: str


class VisibilityRequest(BaseModel):
    is_public: bool


@admin.post("/login")
def admin_login(body: LoginRequest):
    """Checks the submitted password against ADMIN_PASSWORD_SALT/HASH (see
    auth.py) and, if correct, returns a signed token good for a week. The
    frontend stores this and sends it back as 'Authorization: Bearer <token>'
    on every other /admin/* call."""
    if not auth.verify_password(body.password):
        raise HTTPException(401, "wrong password")
    return {"token": auth.issue_token()}


@admin.get("/clubs")
def admin_list_clubs(_: None = Depends(require_admin)):
    """Every club (including ones already hidden from the public list),
    with its current is_public flag -- what the admin page's toggle list is
    built from."""
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT short_name, name, city, is_public FROM club WHERE short_name != 'IND' ORDER BY name"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


@admin.patch("/clubs/{short_name}/visibility")
def admin_set_club_visibility(short_name: str, body: VisibilityRequest, _: None = Depends(require_admin)):
    """Flips one club's is_public flag -- see /clubs/list's docstring for
    what this does (and doesn't) hide."""
    conn = get_conn()
    try:
        club_id = get_club_id(conn, short_name)
        conn.execute("UPDATE club SET is_public = ? WHERE id = ?", (body.is_public, club_id))
        conn.commit()
        return {"short_name": short_name, "is_public": body.is_public}
    finally:
        conn.close()


@admin.post("/clubs/show-all")
def admin_show_all_clubs(_: None = Depends(require_admin)):
    conn = get_conn()
    try:
        conn.execute("UPDATE club SET is_public = ?", (True,))
        conn.commit()
        return {"public": "all"}
    finally:
        conn.close()


@admin.post("/clubs/{short_name}/show-only")
def admin_show_only_club(short_name: str, _: None = Depends(require_admin)):
    """Makes `short_name` the only club in the public list."""
    conn = get_conn()
    try:
        club_id = get_club_id(conn, short_name)
        conn.execute("UPDATE club SET is_public = (id = ?)", (club_id,))
        conn.commit()
        return {"public": [short_name]}
    finally:
        conn.close()


if ADMIN_ENABLED:
    app.include_router(admin)


@app.get("/athletes/search")
def search_athletes(name: str, exact: bool = False):
    """Resolve a name to athlete id(s) — matches current name or any past alias."""
    conn = get_conn()
    try:
        if exact:
            # Current name or any former name (athlete_alias).
            rows = conn.execute("""
                SELECT DISTINCT a.id, a.name, a.female, a.birth_year, a.birthday
                FROM athlete a
                LEFT JOIN athlete_alias al ON al.athlete_id = a.id
                WHERE a.name = ? OR al.name_variant = ?
            """, (name, name)).fetchall()
        else:
            like = f'%{name}%'
            rows = conn.execute("""
                SELECT DISTINCT a.id, a.name, a.female, a.birth_year, a.birthday
                FROM athlete a
                LEFT JOIN athlete_alias al ON al.athlete_id = a.id
                WHERE a.name LIKE ? OR al.name_variant LIKE ?
            """, (like, like)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# World/Europe ranks are switched off for now (see wiki/rankings.md): the
# columns stay in the database, but responses leave them out. Set to True,
# together with pipeline/weekly_update.py INTERNATIONAL_RANKS, to bring them
# back.
INTERNATIONAL_RANKS = False
INTERNATIONAL_RANK_FIELDS = tuple(
    f'{scope}_rank_{bracket}'
    for scope in ('world', 'europe') for bracket in ('senior', 'u23', 'u20', 'u18')
)


def _drop_international(row):
    if not INTERNATIONAL_RANKS:
        for field in INTERNATIONAL_RANK_FIELDS:
            row.pop(field, None)
    return row


def _rank_history(conn, raceathlete_ids):
    """rank_snapshot rows (one per wa_ranking run) for these raceathletes:
    {raceathlete_id: [snapshot, ...]}, oldest first. Shows how a result's
    rank moved over the season even though the mark itself never changed."""
    if not raceathlete_ids:
        return {}
    placeholders = ','.join('?' * len(raceathlete_ids))
    rows = conn.execute(f"""
        SELECT raceathlete_id, scrape_date, scrape_week,
               world_rank_senior, world_rank_u23, world_rank_u20, world_rank_u18,
               europe_rank_senior, europe_rank_u23, europe_rank_u20, europe_rank_u18,
               national_rank_senior, national_rank_u23, national_rank_u20,
               national_rank_u18, national_rank_u16, national_rank_u14
        FROM rank_snapshot
        WHERE raceathlete_id IN ({placeholders})
        ORDER BY raceathlete_id, scrape_date, scrape_week
    """, raceathlete_ids).fetchall()
    history = defaultdict(list)
    for row in rows:
        d = _drop_international(dict(row))
        raceathlete_id = d.pop('raceathlete_id')
        history[raceathlete_id].append(d)
    return dict(history)


def _career_rows(conn, athlete_id: int, season_id: Optional[int] = None):
    """Rows for an athlete's results page: every season, or one season when
    season_id is given. Each row carries its rank_history."""
    query = """
        SELECT ra.id AS raceathlete_id,
               s.year, d.name AS discipline, d.indoor, d.higher_is_better, r.mark, r.mark_value,
               r.wind, r.wind_assisted, r.exclude_from_ranking, r.city, r.date, r.wa_points, r.info,
               ra.world_rank_senior, ra.world_rank_u23, ra.world_rank_u20, ra.world_rank_u18,
               ra.europe_rank_senior, ra.europe_rank_u23, ra.europe_rank_u20, ra.europe_rank_u18,
               ra.national_rank_senior, ra.national_rank_u23, ra.national_rank_u20,
               ra.national_rank_u18, ra.national_rank_u16, ra.national_rank_u14,
               c.short_name AS club,
               (SELECT COUNT(*) FROM raceathlete ra2 WHERE ra2.race_id = r.id) AS team_size
        FROM raceathlete ra
        JOIN race r ON r.id = ra.race_id
        JOIN discipline d ON d.id = r.discipline_id
        JOIN season s ON s.id = r.season_id
        LEFT JOIN clubathlete ca ON ca.athlete_id = ra.athlete_id AND ca.season_id = r.season_id
        LEFT JOIN club c ON c.id = ca.club_id
        WHERE ra.athlete_id = ?
    """
    params = [athlete_id]
    if season_id is not None:
        query += " AND r.season_id = ?"
        params.append(season_id)
    query += " ORDER BY r.date"
    results = [_drop_international(dict(row)) for row in conn.execute(query, params).fetchall()]

    history_by_raceathlete = _rank_history(conn, [r['raceathlete_id'] for r in results])
    for r in results:
        r['rank_history'] = history_by_raceathlete.get(r.pop('raceathlete_id'), [])
    return results


@app.get("/athletes/{athlete_id}/career")
def get_athlete_career(athlete_id: int):
    conn = get_conn()
    try:
        athlete = conn.execute('SELECT * FROM athlete WHERE id = ?', (athlete_id,)).fetchone()
        if athlete is None:
            raise HTTPException(404, f"unknown athlete id {athlete_id}")
        return {"athlete": dict(athlete), "results": _career_rows(conn, athlete_id)}
    finally:
        conn.close()


@app.get("/athletes/{athlete_id}/{year}")
def get_athlete_single_year(athlete_id: int, year: int):
    conn = get_conn()
    try:
        athlete = conn.execute('SELECT * FROM athlete WHERE id = ?', (athlete_id,)).fetchone()
        if athlete is None:
            raise HTTPException(404, f"unknown athlete id {athlete_id}")
        season_id = resolve_season_year(conn, year)
        return {"athlete": dict(athlete), "year": year, "results": _career_rows(conn, athlete_id, season_id)}
    finally:
        conn.close()


def _individual_best_scores(conn, club_id, season_id):
    """Each athlete's best-scoring individual result per discipline for this
    club and season. Only results with WA points (scored at build time)
    count; relays (r.info IS NOT NULL) are handled by _relay_best_scores.
    Indoor and outdoor are separate disciplines, so they rank separately."""
    rows = conn.execute("""
        SELECT ra.athlete_id, a.name AS athlete_name, d.id AS discipline_id,
               d.name AS discipline, d.indoor, r.mark, r.mark_value, r.date,
               r.city, r.wa_points
        FROM clubathlete ca
        JOIN raceathlete ra ON ra.athlete_id = ca.athlete_id
        JOIN race r ON r.id = ra.race_id AND r.season_id = ca.season_id
        JOIN discipline d ON d.id = r.discipline_id
        JOIN athlete a ON a.id = ra.athlete_id
        WHERE ca.club_id = ? AND ca.season_id = ?
          AND r.info IS NULL AND r.wa_points IS NOT NULL
    """, (club_id, season_id)).fetchall()

    # Keep the whole best row per (athlete, discipline), not just its points.
    best = {}
    for row in rows:
        key = (row['athlete_id'], row['discipline_id'])
        current = best.get(key)
        if current is None or row['wa_points'] > current['wa_points']:
            best[key] = row
    return [dict(r) for r in best.values()]


def _relay_best_scores(conn, club_id, season_id):
    """The club's best-scoring relay per discipline this season, with all
    runners' names in athlete_name. A relay counts when any of its runners
    was on the club's roster that season. National-team relays
    (is_club_team = 0) are left out: they weren't run for the club."""
    rows = conn.execute("""
        SELECT DISTINCT r.id AS race_id, d.id AS discipline_id, d.name AS discipline,
               d.indoor, r.mark, r.mark_value, r.date, r.city, r.wa_points
        FROM clubathlete ca
        JOIN raceathlete ra ON ra.athlete_id = ca.athlete_id
        JOIN race r ON r.id = ra.race_id AND r.season_id = ca.season_id
        JOIN discipline d ON d.id = r.discipline_id
        WHERE ca.club_id = ? AND ca.season_id = ?
          AND r.info IS NOT NULL AND r.wa_points IS NOT NULL AND r.is_club_team = 1
    """, (club_id, season_id)).fetchall()

    best = {}
    for row in rows:
        key = row['discipline_id']
        current = best.get(key)
        if current is None or row['wa_points'] > current['wa_points']:
            best[key] = row

    results = []
    for row in best.values():
        legs = conn.execute("""
            SELECT a.name FROM raceathlete ra
            JOIN athlete a ON a.id = ra.athlete_id
            WHERE ra.race_id = ?
            ORDER BY a.name
        """, (row['race_id'],)).fetchall()
        d = dict(row)
        d['athlete_id'] = None
        d['athlete_name'] = ', '.join(leg['name'] for leg in legs)
        results.append(d)
    return results


def _assign_competition_ranks(rows):
    """Sorts by WA points and numbers them with ties sharing a rank
    (1, 2, 2, 4, ...)."""
    ranked = sorted(rows, key=lambda r: -r['wa_points'])
    prev_points, rank = None, 0
    for i, r in enumerate(ranked, 1):
        if r['wa_points'] != prev_points:
            rank = i
        r['rank'] = rank
        prev_points = r['wa_points']
    return ranked


@app.get("/clubs/{short_name}/statistics")
def get_club_statistics(short_name: str, response: Response,
                        year: int = Query(..., description="season year"),
                        v: Optional[str] = Query(None, description="data version from /version")):
    """The club's best individual result per discipline plus its best relay
    per discipline, ranked together by WA points. Cached per data version
    (see "Response cache")."""
    conn = get_conn()
    try:
        club_id = get_club_id(conn, short_name)
        season_id = resolve_season_year(conn, year)
        version = data_version(conn)

        def compute():
            individual = _individual_best_scores(conn, club_id, season_id)
            relay = _relay_best_scores(conn, club_id, season_id)
            ranking = _assign_competition_ranks(individual + relay)
            return {
                "club": short_name,
                "year": year,
                "wa_points_total": sum(r['wa_points'] for r in ranking),
                "ranking": ranking,
            }

        result = cached(("statistics", club_id, year), version, compute)
        browser_cacheable(response, v, version)
        return result
    finally:
        conn.close()


# Club records: see wiki/club-records.md for the rules in one place.
#
# Age range (season year minus birth year) for each has.hr record category.
# U20 and younger nest (a U16 mark also counts for U18 and U20); U23 is
# ages 20-22 only, matching every U23 holder on has.hr.
RECORD_CATEGORY_AGES = {
    "senior": (None, None),
    "u23": (20, 22),
    "u20": (None, 19),
    "u18": (None, 17),
    "u16": (None, 15),
    "u14": (None, 13),
}

# Results in has.hr's season tables that its record lists don't accept
# (found with tools/check_records.py). They stay in rankings but never count
# as a record. Key: (date, mark, athlete surname).
RECORD_NOT_ACCEPTED = {
    ("2016-12-17", "2,09", "MRČIĆ"),      # U18 indoor high jump; has.hr: 2,06
    ("2015-12-29", "4,81", "PREKL"),      # U18 indoor pole vault; has.hr: 4,80
    ("2016-05-15", "6564", "ŠIROKI"),     # U20 decathlon (senior implements)
    ("2015-05-16", "67,70", "ZEMUNIK"),   # U20 javelin
    ("2013-10-13", "4157", "ČUKMAN"),     # U16 hexathlon
    ("2003-02-16", "8,10", "ERGOTIĆ"),    # senior indoor long jump; has.hr: 8,08
    ("2026-11-08", "35:33", "DELIĆ"),     # U20 10 km road; has.hr: 35:37
}


def _record_accepted(row):
    surname = (row["athlete_name"] or "").split()[-1:] or [""]
    return (str(row["date"]), row["mark"], surname[0].upper()) not in RECORD_NOT_ACCEPTED


# Relays before 2009 have no runners (so no birth years). They fit a category
# when one of these age-group tables lists them (race.age_groups): a relay in
# the U16 table only has U16 runners, so it also counts for U18 and U20.
# None = any table (senior).
RECORD_CATEGORY_LISTINGS = {
    "senior": None,
    "u23": {"ms"},
    "u20": {"jj", "mj", "dd", "md"},
    "u18": {"mj", "dd", "md"},
    "u16": {"dd", "md"},
    "u14": {"md"},
}


# has.hr keeps a hand time (one decimal) for events up to 400 m on its own
# line under the event rather than comparing it with electronic times
# (e.g. Melnjak's U18 400 m: 46,63 and 46,1 by hand). We do the same; the
# hand line is only shown when it's faster than the electronic record.
# Longer events timed to a tenth are ordinary records.
HAND_TIME_RE = re.compile(r"[\d:]*\d,\d")
SHORT_EVENT_RE = re.compile(r"^(?:(\d+) x )?(\d+) m\b")


def _second_line(label, row):
    """None for the event's main record, or "ručno" for a hand time that
    goes on its own line."""
    if row["higher_is_better"]:
        return None
    distance = SHORT_EVENT_RE.match(label)
    if distance and HAND_TIME_RE.fullmatch((row["mark"] or "").strip()) \
            and int(distance[1] or 1) * int(distance[2]) <= 400:
        return "ručno"
    return None


def _fits_category(season_year, birth_years, ages):
    youngest, oldest = ages
    if youngest is None and oldest is None:
        return True
    return all(
        b is not None
        and (youngest is None or season_year - b >= youngest)
        and (oldest is None or season_year - b <= oldest)
        for b in birth_years
    )


@app.get("/clubs/{short_name}/records/all")
def get_all_club_records(short_name: str, response: Response, year: Optional[int] = None,
                         v: Optional[str] = Query(None, description="data version from /version")):
    """Every record table of a club in one response, for the records page:
    tables[category][men|women][outdoor|indoor] = [record, ...].
    Same rules as get_club_records. Cached per data version (see "Response cache");
    when `v` matches the current version the browser may cache it too."""
    conn = get_conn()
    try:
        club_id = get_club_id(conn, short_name)
        season_id = resolve_season_year(conn, year) if year is not None else None
        version = data_version(conn)
        tables = cached(("records", club_id, year), version,
                        lambda: _compute_all_records(conn, club_id=club_id, season_id=season_id))
        browser_cacheable(response, v, version)
        return {"club": short_name, "year": year, "version": version, "tables": tables}
    finally:
        conn.close()


@app.get("/clubs/{short_name}/records")
def get_club_records(
    short_name: str,
    year: Optional[int] = None,
    female: Optional[bool] = Query(None, description="true = women's records, false = men's; omit for both"),
    category: str = Query("senior", description="senior, u23, u20, u18, u16 or u14 (as on has.hr)"),
):
    """Club records the way has.hr lists national records: the best legal
    mark by someone on the club's roster, for each event in has.hr's record
    list for that sex and category (app/record_events.py, in has.hr's order).

    - year omitted: all-time; otherwise that season only.
    - Wind-assisted / irregular marks (exclude_from_ranking) don't count.
    - Ties: the earlier mark keeps the record.
    - Hand times up to 400 m get their own "(ručno)" line (_second_line).
    - Relays: fit a category if all runners do, or if that category's
      tables list the relay (pre-2009 relays have no runners). National-team
      relays never count.
    """
    if category not in RECORD_CATEGORY_AGES:
        raise HTTPException(400, f"category must be one of: {', '.join(RECORD_CATEGORY_AGES)}")

    conn = get_conn()
    try:
        club_id = get_club_id(conn, short_name)
        season_id = resolve_season_year(conn, year) if year is not None else None
        records = _compute_records(conn, club_id=club_id, season_id=season_id, female=female,
                                   category=category)
        return {"club": short_name, "year": year, "female": female, "category": category, "records": records}
    finally:
        conn.close()



def _compute_records(conn, club_id=None, season_id=None, female=None, category="senior"):
    """Best legal mark per has.hr record event (rules: get_club_records).
    club_id=None runs over the whole database, i.e. national records as far
    as our data goes (used by tools/check_records.py)."""
    return _pick_records(_record_candidates(conn, club_id, season_id, female), category, female)


def _compute_all_records(conn, club_id=None, season_id=None):
    """All categories, both sexes, split outdoor/indoor, from one set of
    queries: {category: {"men"|"women": {"outdoor"|"indoor": [record, ...]}}}."""
    candidates = _record_candidates(conn, club_id, season_id, None)
    tables = {}
    for category in RECORD_CATEGORY_AGES:
        split = {sex: {"outdoor": [], "indoor": []} for sex in ("men", "women")}
        for record in _pick_records(candidates, category, None):
            split["women" if record["female"] else "men"]["indoor" if record["indoor"] else "outdoor"].append(record)
        tables[category] = split
    return tables


def _record_candidates(conn, club_id, season_id, female):
    """Every legal result that could be a record (limited to the club's
    roster that season when club_id is given), as dicts. Relays carry their
    runners' names in athlete_name (or the team name before 2009) and their
    birth years in leg_birth_years."""
    # A relay appears once per runner; DISTINCT collapses those because relay
    # rows don't select athlete columns.
    roster_join = ""
    filters = "r.mark_value IS NOT NULL AND r.exclude_from_ranking = 0 AND r.is_club_team = 1"
    params = []
    filter_params = []
    if club_id is not None:
        roster_join = ("JOIN clubathlete ca ON ca.athlete_id = ra.athlete_id "
                       "AND ca.season_id = r.season_id AND ca.club_id = ?")
        params.append(club_id)
    if season_id is not None:
        filters += " AND r.season_id = ?"
        filter_params.append(season_id)
    if female is not None:
        filters += " AND (d.female = ? OR d.name LIKE '%(mix)%')"
        filter_params.append(int(female))
    params += filter_params

    rows = conn.execute(f"""
        SELECT DISTINCT r.id AS race_id, d.id AS discipline_id, d.name AS discipline,
               d.indoor, d.female, d.higher_is_better, r.info, r.mark, r.mark_value,
               r.wind, r.date, r.city, r.age_groups, s.year,
               CASE WHEN r.info IS NULL THEN a.id END AS athlete_id,
               CASE WHEN r.info IS NULL THEN a.name END AS athlete_name,
               CASE WHEN r.info IS NULL THEN a.birth_year END AS birth_year
        FROM raceathlete ra
        JOIN race r ON r.id = ra.race_id
        {roster_join}
        JOIN discipline d ON d.id = r.discipline_id
        JOIN athlete a ON a.id = ra.athlete_id
        JOIN season s ON s.id = r.season_id
        WHERE {filters}
    """, params).fetchall()

    # Pre-2009 relays without runners: the club comes from the team name
    # (race.club_id), the category from race.age_groups.
    club_filter = ""
    runnerless_params = list(filter_params)
    if club_id is not None:
        club_filter = " AND r.club_id = ?"
        runnerless_params.append(club_id)
    rows += conn.execute(f"""
        SELECT r.id AS race_id, d.id AS discipline_id, d.name AS discipline,
               d.indoor, d.female, d.higher_is_better, r.info, r.mark, r.mark_value,
               r.wind, r.date, r.city, r.age_groups, s.year,
               NULL AS athlete_id, NULL AS athlete_name, NULL AS birth_year
        FROM race r
        JOIN discipline d ON d.id = r.discipline_id
        JOIN season s ON s.id = r.season_id
        WHERE {filters} AND r.info IS NOT NULL{club_filter}
          AND NOT EXISTS (SELECT 1 FROM raceathlete ra WHERE ra.race_id = r.id)
    """, runnerless_params).fetchall()

    # All runners of every relay above, in one query.
    legs = defaultdict(list)
    for leg in conn.execute(f"""
        SELECT ra.race_id, a.name, a.birth_year
        FROM raceathlete ra JOIN athlete a ON a.id = ra.athlete_id
        WHERE ra.race_id IN (
            SELECT r.id FROM raceathlete ra
            JOIN race r ON r.id = ra.race_id
            {roster_join}
            JOIN discipline d ON d.id = r.discipline_id
            WHERE {filters} AND r.info IS NOT NULL
        )
        ORDER BY a.name
    """, params).fetchall():
        legs[leg["race_id"]].append(leg)

    candidates = []
    for row in rows:
        row = dict(row)
        if row["info"] is None:
            if not _record_accepted(row):
                continue
        else:
            race_legs = legs[row["race_id"]]
            row["leg_birth_years"] = [leg["birth_year"] for leg in race_legs]
            # No runners listed: show the team ("MLADOST, ZAGREB").
            row["athlete_name"] = ", ".join(leg["name"] for leg in race_legs) or row["info"]
        candidates.append(row)
    return candidates


def _pick_records(candidates, category, female):
    """The record lines of one category (female=None: both sexes) from
    _record_candidates' rows, sorted: outdoor first, then indoor; within each,
    has.hr's event order, a hand-timed line right after the electronic one."""
    ages = RECORD_CATEGORY_AGES[category]
    listings = RECORD_CATEGORY_LISTINGS[category]

    # Which of our disciplines each has.hr record event covers:
    # (our name, stored female flag, indoor) -> [(female, indoor, position, has.hr name)].
    # Mixed relays are stored as men's disciplines but appear in both lists.
    events = defaultdict(list)
    for sex in ([female] if female is not None else [False, True]):
        for indoor in (False, True):
            for position, (label, names) in enumerate(RECORD_EVENTS.get((category, sex, indoor), [])):
                for name in names:
                    stored_female = False if "(mix)" in name else sex
                    events[(name, stored_female, indoor)].append((sex, indoor, position, label))

    best = {}
    for row in candidates:
        targets = events.get((row["discipline"], bool(row["female"]), bool(row["indoor"])))
        if not targets:
            continue  # not an event this category keeps records in
        if row["info"] is not None:
            birth_years = row["leg_birth_years"]
            # A relay listed in an age group's table belongs to that group,
            # even if the runners' birth years we have disagree or are missing.
            listed = set((row["age_groups"] or "").split(","))
            listed_here = listings is None or bool(listed & listings)
            ages_fit = (bool(birth_years) and None not in birth_years
                        and _fits_category(row["year"], birth_years, ages))
            if not (listed_here or ages_fit):
                continue
        elif not _fits_category(row["year"], [row["birth_year"]], ages):
            continue

        for target in targets:
            target = (*target, _second_line(target[3], row))
            current = best.get(target)
            if current is None:
                best[target] = row
                continue
            value, current_value = row["mark_value"], current["mark_value"]
            if abs(value - current_value) < 1e-9:
                better = str(row["date"] or "9999") < str(current["date"] or "9999")
            elif row["higher_is_better"]:
                better = value > current_value
            else:
                better = value < current_value
            if better:
                best[target] = row

    records = []
    for (sex, indoor, position, label, line), row in sorted(best.items(), key=lambda item: (
            item[0][1], item[0][0], item[0][2], item[0][4] or "")):
        main = best.get((sex, indoor, position, label, None))
        if line and main is not None and main["mark_value"] <= row["mark_value"]:
            continue
        record = {k: v for k, v in row.items()
                  if k not in ("race_id", "info", "higher_is_better", "age_groups", "leg_birth_years")}
        if row["info"] is not None:
            record["birth_year"] = None
        record.update(discipline=f"{label} ({line})" if line else label, female=sex, indoor=indoor)
        records.append(record)
    return records
