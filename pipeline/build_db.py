"""Step 3 of the weekly update: load the parsed season tables into the
database (schema: SCHEMA_SQL below; backend: app/db.py).

Reads data/tablice_sezone/<year>/* (every year, newest first) and the club
directory in data/tablice_sezone/klubovi/.

Incremental by default: what's already in the database is kept and only new
results are added. That matters because has.hr's season tables only show
each athlete's current season best per event; an earlier mark that was
beaten disappears from has.hr but stays in ours, which is what makes rank
progression over a season possible (pipeline/wa_ranking.py).

  python -m pipeline.build_db           incremental update
  python -m pipeline.build_db --fresh   wipe and rebuild (needed after a
                                        schema or discipline-name change)
  python -m pipeline.build_db --test [--test-week N]   fixture data, SQLite only

How one result line becomes rows: Loader.load_row.
"""

import io
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from app import db

# Windows consoles may not print Croatian letters otherwise.
if sys.stdout.encoding.lower() != 'utf-8':
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from pipeline.parse_tables import (parse_file, parse_clubs_page, normalize_mark, normalize_discipline_name,
                          combined_event_name)
from pipeline.wa_scoring import Scorer, HIGHER_IS_BETTER_COLUMNS, norm_col, resolve_column

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / 'data' / 'tablice_sezone'
CLUBS_DIR = DATA_DIR / 'klubovi'

# Postgres schemas in production; locally data/athletics.db and
# data/athletics_test_build.db (see app/db.py).
PROD_SCHEMA = 'public'
TEST_SCHEMA = 'test_build'

# --- Test mode (--test) ---------------------------------------------------
# A small synthetic dataset under data/test_data/ for trying incremental
# loading without touching real data:
#   tablice_sezone/klubovi/page_1.html  3 fake clubs (AGR/TST/DEM)
#   tablice_sezone/2025/ssm25.html      a closed past season (never changes)
#   tablice_sezone/2026/ssm26.html      the "live" file, overwritten by --test-week
#   snapshots/weekN_ssm26.html          what has.hr would show in week N
# --test-week N copies snapshot N over 2026/ssm26.html, then the normal
# build runs; nothing in the loading code is test-specific.
TEST_DATA_DIR = BASE_DIR / 'data' / 'test_data' / 'tablice_sezone'
TEST_SNAPSHOTS_DIR = BASE_DIR / 'data' / 'test_data' / 'snapshots'

# IND (unattached athletes) isn't a real club, so it doesn't appear in the has.hr club
# directory -- seed it explicitly.
PSEUDO_CLUBS = {
    'IND': 'Individualno',
}

# Bigger mark = better for these events (jumps, throws, combined events, hour
# runs measured in distance). Matched against the normalized discipline name,
# so it also covers youth variants that have no WA scoring table.
HIGHER_IS_BETTER_KEYWORDS = (
    'Dalj', 'Disk', 'Kladivo', 'Koplje', 'Kugla', 'Loptica', 'Motka', 'Troskok',
    'Vis', 'Vortex',
    'Desetoboj', 'Osmoboj', 'Petoboj', 'Sedmoboj', 'Četveroboj', 'Šestoboj', 'Troboj',
    # Ultra time-trial events: the mark is a distance covered in a fixed
    # time, not a time itself, so more is better (see normalize_mark).
    '1 sat', '6 sati', '12 sati', '24 sata',
)

# Representative/national or regional teams show up with these prefixes in relay team names
# (confirmed against the current DB's distinct relay_team_name values, e.g. "REPREZENTACIJA
# HRVATSKE", "REPR. SJ.ZAP. HRVATSKE"); anything else (e.g. "AGRAM, ZAGREB") is a club team.
REPRESENTATIVE_TEAM_PREFIXES = ('REPREZENTACIJA', 'REPR.', 'REPREZ.')

# Full schema, run once for a new database (build() checks for the season
# table). Columns that were added later live in ENSURE_SQL so existing
# databases pick them up without --fresh.
# Written for Postgres; app/db.py translates SERIAL for SQLite. Flags are
# SMALLINT 0/1 (not BOOLEAN) and decimals DOUBLE PRECISION (Postgres' REAL is
# only 4 bytes).
SCHEMA_SQL = """
CREATE TABLE season (
    id   SERIAL PRIMARY KEY,
    year INTEGER UNIQUE NOT NULL
);

CREATE TABLE club (
    id         SERIAL PRIMARY KEY,
    name       TEXT,
    short_name TEXT UNIQUE NOT NULL,
    city       TEXT
);

CREATE TABLE athlete (
    id         SERIAL PRIMARY KEY,
    name_key   TEXT NOT NULL,
    name       TEXT NOT NULL,
    female     SMALLINT,
    birth_year INTEGER,
    birthday   DATE,
    UNIQUE(name_key, birth_year)
);

CREATE TABLE athlete_alias (
    id           SERIAL PRIMARY KEY,
    athlete_id   INTEGER NOT NULL REFERENCES athlete(id),
    name_variant TEXT NOT NULL,
    source_year  INTEGER,
    UNIQUE(athlete_id, name_variant)
);

CREATE TABLE clubathlete (
    id         SERIAL PRIMARY KEY,
    athlete_id INTEGER NOT NULL REFERENCES athlete(id),
    club_id    INTEGER NOT NULL REFERENCES club(id),
    season_id  INTEGER NOT NULL REFERENCES season(id),
    UNIQUE(athlete_id, season_id)
);

CREATE TABLE discipline (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL,
    short_name TEXT,
    info       TEXT,
    indoor     SMALLINT NOT NULL,
    female     SMALLINT NOT NULL,
    standard   SMALLINT NOT NULL DEFAULT 0,
    higher_is_better SMALLINT NOT NULL,
    UNIQUE(name, female, indoor)
);

CREATE TABLE wapoint (
    id            SERIAL PRIMARY KEY,
    discipline_id INTEGER NOT NULL REFERENCES discipline(id),
    mark          TEXT NOT NULL,
    mark_value    DOUBLE PRECISION NOT NULL,
    points        INTEGER NOT NULL,
    UNIQUE(discipline_id, mark_value)
);

CREATE TABLE race (
    id            SERIAL PRIMARY KEY,
    season_id     INTEGER NOT NULL REFERENCES season(id),
    discipline_id INTEGER NOT NULL REFERENCES discipline(id),
    wind          TEXT,
    wind_assisted SMALLINT NOT NULL DEFAULT 0,
    exclude_from_ranking SMALLINT NOT NULL DEFAULT 0,
    info          TEXT,
    mark          TEXT NOT NULL,
    mark_value    DOUBLE PRECISION,
    city          TEXT,
    date          DATE,
    wa_points     INTEGER,
    is_club_team  SMALLINT NOT NULL DEFAULT 1
);

CREATE TABLE raceathlete (
    id          SERIAL PRIMARY KEY,
    race_id     INTEGER NOT NULL REFERENCES race(id),
    athlete_id  INTEGER NOT NULL REFERENCES athlete(id),
    world_rank_senior  INTEGER,
    world_rank_u23     INTEGER,
    world_rank_u20     INTEGER,
    world_rank_u18     INTEGER,
    europe_rank_senior INTEGER,
    europe_rank_u23    INTEGER,
    europe_rank_u20    INTEGER,
    europe_rank_u18    INTEGER,
    national_rank_senior INTEGER,
    national_rank_u23    INTEGER,
    national_rank_u20    INTEGER,
    national_rank_u18    INTEGER,
    national_rank_u16    INTEGER,
    national_rank_u14    INTEGER,
    UNIQUE(race_id, athlete_id)
);

CREATE TABLE rank_snapshot (
    id             SERIAL PRIMARY KEY,
    raceathlete_id INTEGER NOT NULL REFERENCES raceathlete(id),
    scrape_date    DATE,       -- real wa_ranking.py runs: the calendar date it ran on
    scrape_week    INTEGER,    -- wa_ranking.py --test runs: the --test-week number
    world_rank_senior  INTEGER,
    world_rank_u23     INTEGER,
    world_rank_u20     INTEGER,
    world_rank_u18     INTEGER,
    europe_rank_senior INTEGER,
    europe_rank_u23    INTEGER,
    europe_rank_u20    INTEGER,
    europe_rank_u18    INTEGER,
    national_rank_senior INTEGER,
    national_rank_u23    INTEGER,
    national_rank_u20    INTEGER,
    national_rank_u18    INTEGER,
    national_rank_u16    INTEGER,
    national_rank_u14    INTEGER
);

CREATE INDEX idx_raceathlete_athlete ON raceathlete(athlete_id);
CREATE INDEX idx_race_season ON race(season_id);
CREATE INDEX idx_race_discipline ON race(discipline_id);
CREATE INDEX idx_clubathlete_athlete ON clubathlete(athlete_id);
CREATE INDEX idx_clubathlete_club ON clubathlete(club_id);
CREATE INDEX idx_wapoint_lookup ON wapoint(discipline_id, mark_value);
CREATE INDEX idx_rank_snapshot_raceathlete ON rank_snapshot(raceathlete_id);
-- Exactly one row per (raceathlete, real scrape date) -- a re-run on the same
-- calendar day overwrites (see wa_ranking.py's upsert) rather than
-- accumulating duplicates. Partial (WHERE ...) so this doesn't apply to the
-- --test rows, which are NULL here.
CREATE UNIQUE INDEX idx_rank_snapshot_real
    ON rank_snapshot(raceathlete_id, scrape_date) WHERE scrape_date IS NOT NULL;
-- Same idea for --test runs: one row per (raceathlete, test week).
CREATE UNIQUE INDEX idx_rank_snapshot_test
    ON rank_snapshot(raceathlete_id, scrape_week) WHERE scrape_week IS NOT NULL;
"""

# Runs on every build. Everything here is IF NOT EXISTS, so it's safe to
# repeat and lets existing databases gain new tables/columns without --fresh.
ENSURE_SQL = """
CREATE TABLE IF NOT EXISTS rank_snapshot (
    id             SERIAL PRIMARY KEY,
    raceathlete_id INTEGER NOT NULL REFERENCES raceathlete(id),
    scrape_date    DATE,
    scrape_week    INTEGER,
    world_rank_senior  INTEGER,
    world_rank_u23     INTEGER,
    world_rank_u20     INTEGER,
    world_rank_u18     INTEGER,
    europe_rank_senior INTEGER,
    europe_rank_u23    INTEGER,
    europe_rank_u20    INTEGER,
    europe_rank_u18    INTEGER,
    national_rank_senior INTEGER,
    national_rank_u23    INTEGER,
    national_rank_u20    INTEGER,
    national_rank_u18    INTEGER,
    national_rank_u16    INTEGER,
    national_rank_u14    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_rank_snapshot_raceathlete ON rank_snapshot(raceathlete_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_rank_snapshot_real
    ON rank_snapshot(raceathlete_id, scrape_date) WHERE scrape_date IS NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_rank_snapshot_test
    ON rank_snapshot(raceathlete_id, scrape_week) WHERE scrape_week IS NOT NULL;

-- Controls whether a club shows up in the public /clubs/list autocomplete
-- (see api.py's admin endpoints) -- defaults every existing/new club to
-- visible, so this is purely additive and changes nothing until an admin
-- explicitly hides one.
ALTER TABLE club ADD COLUMN IF NOT EXISTS is_public BOOLEAN NOT NULL DEFAULT TRUE;

-- club_id (relays): the club behind the team name ("AGRAM, ZAGREB"), so a
-- relay counts for club records even when has.hr lists no runners
-- (2002-2008). age_groups: every age-group season table listing the result
-- ("mj,jj,ss"). api.py's records accept a relay for those age groups;
-- wa_ranking's national ranks rank each event in the age groups whose
-- tables list it (individual results too).
ALTER TABLE race ADD COLUMN IF NOT EXISTS club_id INTEGER;
ALTER TABLE race ADD COLUMN IF NOT EXISTS age_groups TEXT;

-- build_info.data_version: when the data last changed (set at the end of
-- every build). The API caches responses per version (app/api.py).
CREATE TABLE IF NOT EXISTS build_info (key TEXT PRIMARY KEY, value TEXT NOT NULL);

"""

# Age-group file codes, youngest first (U14 ... senior).
AGE_GROUP_ORDER = ('md', 'dd', 'mj', 'jj', 'ms', 'ss')
# Age-group file code -> its national rank bracket (raceathlete.national_rank_*).
AGE_GROUP_BRACKET = {'ss': 'senior', 'ms': 'u23', 'jj': 'u20', 'mj': 'u18', 'dd': 'u16', 'md': 'u14'}
NATIONAL_BRACKETS = ('senior', 'u23', 'u20', 'u18', 'u16', 'u14')


def merge_age_groups(stored, code):
    """race.age_groups ("mj,jj,ss") with one more age-group code added, in
    AGE_GROUP_ORDER."""
    groups = set(filter(None, (stored or '').split(','))) | {code}
    return ','.join(g for g in AGE_GROUP_ORDER if g in groups)

# club_name_key: accent-free uppercase words, so relay team names
# ("MLADOST, ZAGREB") can be matched to club directory names ("HAAK Mladost").
CLUB_NAME_KEY_RE = re.compile(r'[^A-Z0-9]+')


def club_name_key(text):
    """"HAAK Mladost" -> "HAAK MLADOST"; "Čakovec" -> "CAKOVEC"."""
    folded = unicodedata.normalize('NFKD', text or '').encode('ascii', 'ignore').decode().upper()
    return CLUB_NAME_KEY_RE.sub(' ', folded).strip()


def normalize_name_key(name):
    """Accent-, case- and whitespace-insensitive key for matching the same
    athlete across spellings ("Ivan Šimić" and "IVAN SIMIC")."""
    decomposed = unicodedata.normalize('NFKD', name)
    stripped = ''.join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r'\s+', ' ', stripped).strip().upper()


def is_higher_is_better(discipline_name, wa_column):
    """True if a bigger mark means a better performance (throws, jumps,
    combined events) rather than a smaller one (times)."""
    if wa_column and norm_col(wa_column) in HIGHER_IS_BETTER_COLUMNS:
        return True
    return any(kw in discipline_name for kw in HIGHER_IS_BETTER_KEYWORDS)


def is_club_team(relay_team_name):
    """False for national/regional representative teams (see
    REPRESENTATIVE_TEAM_PREFIXES); True for an actual club's own relay
    team, or when there's no team name to check at all."""
    if not relay_team_name:
        return True
    return not relay_team_name.strip().upper().startswith(REPRESENTATIVE_TEAM_PREFIXES)


def format_mark(value, higher_is_better):
    """Reconstructs a display string for a wapoint mark from its parsed numeric value.
    Not used for scoring (mark_value is authoritative there) -- WA book's own text isn't
    retained by wa_scoring.py, so this is a display-only reconstruction."""
    if higher_is_better:
        return f'{value:.2f}'
    if value >= 60:
        minutes, seconds = divmod(value, 60)
        return f'{int(minutes)}:{seconds:05.2f}'
    return f'{value:.2f}'


class Loader:
    """Holds the state of one build: the connection, in-memory id caches and
    the WA Scorer. load_row() is the entry point for each parsed result."""

    def __init__(self, conn, clubs_dir=CLUBS_DIR):
        self.conn = conn
        self.clubs_dir = clubs_dir
        # Natural key -> database id, so each row is looked up once per run.
        self.athlete_cache = {}
        self.club_cache = {}
        self.season_cache = {}
        self.discipline_cache = {}  # (name, female, indoor) -> (id, higher_is_better)
        self.clubathlete_seen = {}  # (athlete_id, season_id) -> club_id
        self.standard_populated = set()  # discipline_ids already given wapoint rows
        self.race_cache = {}  # physical-race identity -> race_id (see _race_key)
        self.new_race_count = 0  # races actually inserted this run (vs already-known)
        self.relay_state = {}  # relay race_id -> (club_id, age_groups) as stored
        self.race_groups = {}  # individual race_id -> age_groups as stored
        # National ranks = has.hr list positions (ParsedRow.position), per
        # bracket: (race_id, athlete_id) for an individual result, race_id
        # for a relay (every runner gets the team's place). See write_ranks.
        self.individual_ranks = {}
        self.relay_ranks = {}
        self.team_clubs = {}  # (club name key, city key) -> {(words dropped, club code)}
        self.scorer = Scorer()

    def load_existing_state(self):
        """Fills the caches from an existing database, so an incremental run
        recognizes rows it already has (same natural key) and only inserts
        new ones."""
        for year, season_id in self.conn.execute('SELECT year, id FROM season'):
            self.season_cache[year] = season_id
        for name_key, birth_year, athlete_id in self.conn.execute(
                'SELECT name_key, birth_year, id FROM athlete'):
            self.athlete_cache[(name_key, birth_year)] = athlete_id
        for name, female, indoor, higher, discipline_id in self.conn.execute(
                'SELECT name, female, indoor, higher_is_better, id FROM discipline'):
            self.discipline_cache[(name, bool(female), bool(indoor))] = (discipline_id, bool(higher))
        for discipline_id, in self.conn.execute('SELECT id FROM discipline WHERE standard = 1'):
            self.standard_populated.add(discipline_id)
        for athlete_id, club_id, season_id in self.conn.execute(
                'SELECT athlete_id, club_id, season_id FROM clubathlete'):
            self.clubathlete_seen[(athlete_id, season_id)] = club_id
        # Postgres returns DATE columns as datetime.date, but parsed rows carry
        # ISO strings ("2026-12-04"); without this, no dated race would match
        # and an incremental run on Postgres would insert every row again.
        def iso(d):
            return d.isoformat() if hasattr(d, 'isoformat') else d

        # race_cache mirrors the two race_key shapes built in load_row: individual races are
        # keyed by (discipline_id, season_id, athlete_id, mark, date, city) via their single
        # raceathlete row (r.info IS NULL); relay races are keyed by (discipline_id, season_id,
        # relay_team_name, mark, date, city), with the team name stored in race.info.
        for discipline_id, season_id, athlete_id, mark, perf_date, city, race_id in self.conn.execute("""
                SELECT r.discipline_id, r.season_id, ra.athlete_id, r.mark, r.date, r.city, r.id
                FROM race r JOIN raceathlete ra ON ra.race_id = r.id
                WHERE r.info IS NULL"""):
            self.race_cache[(discipline_id, season_id, athlete_id, mark, iso(perf_date), city)] = race_id
        for discipline_id, season_id, info, mark, perf_date, city, race_id in self.conn.execute("""
                SELECT discipline_id, season_id, info, mark, date, city, id
                FROM race WHERE info IS NOT NULL"""):
            self.race_cache[(discipline_id, season_id, info, mark, iso(perf_date), city)] = race_id
        for race_id, club_id, age_groups in self.conn.execute(
                'SELECT id, club_id, age_groups FROM race WHERE info IS NOT NULL'):
            self.relay_state[race_id] = (club_id, age_groups)
        for race_id, age_groups in self.conn.execute(
                'SELECT id, age_groups FROM race WHERE info IS NULL'):
            self.race_groups[race_id] = age_groups

    def get_season_id(self, year):
        """Get-or-create, like the other get_*_id methods: cached id, or
        INSERT and cache the new id."""
        if year in self.season_cache:
            return self.season_cache[year]
        cur = self.conn.execute('INSERT INTO season(year) VALUES (?) RETURNING id', (year,))
        new_id = cur.fetchone()[0]
        self.season_cache[year] = new_id
        return new_id

    def seed_clubs(self):
        """Populates the `club` table from the scraped has.hr club directory
        pages, plus the hardcoded PSEUDO_CLUBS. Runs every time (not just for
        a fresh DB) -- `ON CONFLICT ... DO NOTHING` makes re-running this
        against clubs already in the DB a harmless no-op."""
        self.known_club_codes = set()
        # Numeric page order (page_10 after page_9).
        for page in sorted(self.clubs_dir.glob('page_*.html'), key=lambda p: int(p.stem.split('_')[1])):
            for code, name, city in parse_clubs_page(page):
                if code in self.known_club_codes:
                    continue
                self.known_club_codes.add(code)
                self.conn.execute(
                    'INSERT INTO club(short_name, name, city) VALUES (?, ?, ?) '
                    'ON CONFLICT (short_name) DO NOTHING',
                    (code, name, city),
                )
        for code, name in PSEUDO_CLUBS.items():
            self.known_club_codes.add(code)
            self.conn.execute(
                'INSERT INTO club(short_name, name, city) VALUES (?, ?, NULL) '
                'ON CONFLICT (short_name) DO NOTHING',
                (code, name),
            )
        # Index for club_for_team: every trailing part of a club's name
        # ("AK Novi Zagreb" -> "AK NOVI ZAGREB", "NOVI ZAGREB", "ZAGREB"),
        # with how many leading words were dropped to get it.
        self.team_clubs = {}
        for code, name, city in self.conn.execute('SELECT short_name, name, city FROM club'):
            words = club_name_key(name).split()
            for dropped in range(len(words)):
                key = (' '.join(words[dropped:]), club_name_key(city))
                self.team_clubs.setdefault(key, set()).add((dropped, code))

    def club_for_team(self, team_name):
        """Club id for a relay team name "MLADOST, ZAGREB" or
        "KVARNER-AUTOTRANS, RIJEKA" (sponsor after a hyphen), matched on
        name and city; None when no single club fits (defunct clubs,
        national teams)."""
        name, _, city = (team_name or '').rpartition(',')
        if not name:
            return None
        parts = name.split('-')
        for n in range(len(parts), 0, -1):
            candidates = self.team_clubs.get((club_name_key('-'.join(parts[:n])), club_name_key(city)))
            if candidates:
                # The club whose own name needed the fewest words dropped:
                # "ZAGREB, ZAGREB" is AK Zagreb, not AK Novi Zagreb.
                fewest = min(dropped for dropped, _ in candidates)
                codes = {code for dropped, code in candidates if dropped == fewest}
                return self.get_club_id(codes.pop()) if len(codes) == 1 else None
        return None

    def resolve_club_code(self, code):
        # Codes not in has.hr's current club directory (defunct or renamed
        # clubs, parser leftovers) count as unattached.
        if not code or code not in self.known_club_codes:
            return 'IND'
        return code

    def get_club_id(self, code):
        if code in self.club_cache:
            return self.club_cache[code]
        cur = self.conn.execute('SELECT id FROM club WHERE short_name = ?', (code,))
        club_id = cur.fetchone()[0]
        self.club_cache[code] = club_id
        return club_id

    def get_athlete_id(self, name, birth_year, birth_date, gender, year):
        """Get-or-create an athlete by (name key, birth year).

        `gender` is None for mixed-relay runners: the race is mixed, so it
        says nothing about the runner. `female` then stays NULL until a
        result that does tell us fills it in."""
        name_key = normalize_name_key(name)
        cache_key = (name_key, birth_year)
        athlete_id = self.athlete_cache.get(cache_key)
        female = None if gender is None else int(gender == 'F')
        if athlete_id is None:
            # New athlete.
            cur = self.conn.execute(
                'INSERT INTO athlete(name_key, name, female, birth_year, birthday) '
                'VALUES (?, ?, ?, ?, ?) RETURNING id',
                (name_key, name, female, birth_year, birth_date),
            )
            athlete_id = cur.fetchone()[0]
            self.athlete_cache[cache_key] = athlete_id
        else:
            # Known athlete: only fill gaps, never overwrite known values.
            if birth_date:
                self.conn.execute(
                    'UPDATE athlete SET birthday = ?, name = ? WHERE id = ? AND birthday IS NULL',
                    (birth_date, name, athlete_id),
                )
            if female is not None:
                self.conn.execute(
                    'UPDATE athlete SET female = ? WHERE id = ? AND female IS NULL',
                    (female, athlete_id),
                )
        # Every spelling seen is kept as an alias, so search finds old
        # spellings and maiden names too.
        self.conn.execute(
            'INSERT INTO athlete_alias(athlete_id, name_variant, source_year) '
            'VALUES (?, ?, ?) ON CONFLICT (athlete_id, name_variant) DO NOTHING',
            (athlete_id, name, year),
        )
        return athlete_id

    def note_club_membership(self, athlete_id, club_id, season_id, year, name):
        """Records that an athlete competed for a given club in a given
        season -- but an athlete should only belong to ONE club per season,
        so this also detects (and warns about, rather than silently
        overwriting) the rare case where the source data disagrees with
        itself about which club someone was on."""
        key = (athlete_id, season_id)
        prev = self.clubathlete_seen.get(key)
        if prev is None:
            self.clubathlete_seen[key] = club_id
            self.conn.execute(
                'INSERT INTO clubathlete(athlete_id, club_id, season_id) VALUES (?, ?, ?)',
                (athlete_id, club_id, season_id),
            )
        elif prev != club_id:
            print(f"  WARN {name} ({year}): conflicting club codes in same season, "
                  f"keeping first seen")

    def get_discipline_id(self, raw_name, age_group_code, gender, indoor, non_club_relay=False,
                          combined_version=None):
        # Combined events carry their version (event set and implements) in
        # the name, so U18 heptathlon and senior heptathlon stay separate
        # (see parse_tables.combined_version_label).
        combined = combined_event_name(raw_name)
        if combined:
            name = f'{combined} ({combined_version})' if combined_version else combined
        else:
            name = normalize_discipline_name(raw_name, age_group_code)
        # Mixed relays get their own discipline ("4x400m (mix)"), stored with
        # female = 0; see load_row for how they're scored.
        if gender == 'X':
            name += ' (mix)'
        # National-team relays ("REPREZENTACIJA HRVATSKE") get their own
        # "... - ne klubska" discipline so they never count as a club's.
        if non_club_relay:
            name += ' - ne klubska'
        return self.discipline_id_for(name, gender == 'F', indoor), name

    def discipline_id_for(self, name, female, indoor):
        """Id of the discipline with this exact (canonical) name, created on
        first use."""
        key = (name, bool(female), bool(indoor))
        entry = self.discipline_cache.get(key)
        if entry is None:
            higher = is_higher_is_better(name, None)
            cur = self.conn.execute(
                'INSERT INTO discipline(name, indoor, female, standard, higher_is_better) '
                'VALUES (?, ?, ?, 0, ?) RETURNING id',
                (name, int(indoor), int(female), int(higher)),
            )
            entry = (cur.fetchone()[0], higher)
            self.discipline_cache[key] = entry
        return entry[0]

    def maybe_populate_wapoint(self, discipline_id, wa_column, gender):
        """Lazily fills in the wapoint (mark -> WA points) lookup table for
        one discipline, the first time that discipline is seen with a known
        WA scoring column -- there's no need to do this per-row, since the
        table is the same for every row of the same discipline/gender."""
        if discipline_id in self.standard_populated:
            return
        column = norm_col(wa_column)
        table = self.scorer.tables.get(gender, {}).get(column)
        if not table:
            return
        self.standard_populated.add(discipline_id)
        self.conn.execute('UPDATE discipline SET standard = 1 WHERE id = ?', (discipline_id,))
        higher = column in HIGHER_IS_BETTER_COLUMNS
        rows = [
            (discipline_id, format_mark(value, higher), value, points)
            for value, points in table.items()
        ]
        self.conn.executemany(
            'INSERT INTO wapoint(discipline_id, mark, mark_value, points) '
            'VALUES (?, ?, ?, ?) ON CONFLICT (discipline_id, mark_value) DO NOTHING',
            rows,
        )

    def load_row(self, row):
        """Loads one ParsedRow.

        has.hr repeats the same result in every age-group table the athlete
        qualifies for (identical mark, date and venue in dd/mj/jj/ss...). A race
        row is the physical result, so a repeat reuses it: race_cache finds it
        by its natural key (race_key below), and raceathlete's
        UNIQUE(race_id, athlete_id) drops the duplicate link."""
        season_id = self.get_season_id(row.year)
        # Computed up front (not just inside the relay branch below) since
        # get_discipline_id needs to know it too, to route a non-club relay
        # into its own "... - ne klubska" discipline rather than the club's.
        club_team = row.is_relay and is_club_team(row.relay_team_name)
        discipline_id, disc_name = self.get_discipline_id(
            row.discipline, row.age_group_code, row.gender, row.indoor,
            non_club_relay=row.is_relay and not club_team,
            combined_version=row.combined_version,
        )
        mark_value = normalize_mark(row.mark_raw)

        wa_column = resolve_column(row.discipline, row.gender, row.age_group_code, row.indoor)
        wa_points = None
        if wa_column:
            # Mixed relays score against WA's mixed table, which is stored
            # under 'M' like every other column.
            score_gender = 'M' if row.gender == 'X' else row.gender
            self.maybe_populate_wapoint(discipline_id, wa_column, score_gender)
            if mark_value is not None:
                wa_points = self.scorer.score(score_gender, wa_column, mark_value)

        if not row.is_relay:
            # --- Individual result branch ---
            club_code = self.resolve_club_code(row.club_code)
            club_id = self.get_club_id(club_code)
            athlete_id = self.get_athlete_id(
                row.name, row.birth_year, row.birth_date, row.gender, row.year,
            )
            self.note_club_membership(athlete_id, club_id, season_id, row.year, row.name)

            # Natural key of an individual race (load_existing_state mirrors it).
            race_key = (discipline_id, season_id, athlete_id, row.mark_raw, row.perf_date,
                        row.location)
            race_id = self.race_cache.get(race_key)
            if race_id is None:
                cur = self.conn.execute(
                    'INSERT INTO race(season_id, discipline_id, wind, wind_assisted, '
                    'exclude_from_ranking, mark, mark_value, city, date, wa_points) '
                    'VALUES (?,?,?,?,?,?,?,?,?,?) RETURNING id',
                    (season_id, discipline_id, row.wind, int(row.wind_assisted),
                     int(row.exclude_from_ranking), row.mark_raw, mark_value, row.location,
                     row.perf_date, wa_points),
                )
                race_id = cur.fetchone()[0]
                self.race_cache[race_key] = race_id
                self.new_race_count += 1
            self.conn.execute(
                'INSERT INTO raceathlete(race_id, athlete_id) VALUES (?, ?) '
                'ON CONFLICT (race_id, athlete_id) DO NOTHING',
                (race_id, athlete_id),
            )
            # Every age-group table listing this result (see ENSURE_SQL),
            # added on each sighting; only written when it grew.
            stored_groups = self.race_groups.get(race_id)
            groups = merge_age_groups(stored_groups, row.age_group_code)
            if groups != stored_groups:
                self.conn.execute('UPDATE race SET age_groups = ? WHERE id = ?', (groups, race_id))
                self.race_groups[race_id] = groups
            self.note_rank(self.individual_ranks, (race_id, athlete_id), row)
        else:
            # --- Relay result branch ---
            race_key = (discipline_id, season_id, row.relay_team_name, row.mark_raw,
                        row.perf_date, row.location)
            race_id = self.race_cache.get(race_key)
            if race_id is None:
                cur = self.conn.execute(
                    'INSERT INTO race(season_id, discipline_id, wind, wind_assisted, '
                    'exclude_from_ranking, info, mark, mark_value, city, date, wa_points, '
                    'is_club_team) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id',
                    (season_id, discipline_id, row.wind, int(row.wind_assisted),
                     int(row.exclude_from_ranking), row.relay_team_name, row.mark_raw,
                     mark_value, row.location, row.perf_date, wa_points, int(club_team)),
                )
                race_id = cur.fetchone()[0]
                self.race_cache[race_key] = race_id
                self.new_race_count += 1
            # The team's club and every age-group file listing this relay
            # (see ENSURE_SQL). Re-checked on every sighting so existing rows
            # pick both up too; only written when something changed.
            stored_club, stored_groups = self.relay_state.get(race_id, (None, None))
            groups = merge_age_groups(stored_groups, row.age_group_code)
            club_id = self.club_for_team(row.relay_team_name) if club_team else None
            if (club_id, groups) != (stored_club, stored_groups):
                self.conn.execute('UPDATE race SET club_id = ?, age_groups = ? WHERE id = ?',
                                  (club_id, groups, race_id))
                self.relay_state[race_id] = (club_id, groups)
            self.note_rank(self.relay_ranks, race_id, row)
            # Link every leg runner of this relay to the same race row --
            # this is *why* a relay race can have multiple raceathlete rows
            # (one per leg) where an individual race only ever has one.
            for leg_name, leg_birth_year in row.relay_legs:
                leg_gender = row.gender if row.gender != 'X' else None
                leg_athlete_id = self.get_athlete_id(
                    leg_name, leg_birth_year, None, leg_gender, row.year,
                )
                self.conn.execute(
                    'INSERT INTO raceathlete(race_id, athlete_id) VALUES (?, ?) '
                    'ON CONFLICT (race_id, athlete_id) DO NOTHING',
                    (race_id, leg_athlete_id),
                )


    @staticmethod
    def note_rank(ranks, key, row):
        """Remembers a row's list position as its national rank in the
        row's bracket. has.hr occasionally lists a result twice in one age
        group with different numbers (2002 mjm02 prints the U18 3000 m list
        twice, once with a runner missing; 2019 ssm19's mixed 4x400 m lacks
        a team ssw19 has): the higher number wins, since a line missing from
        a list can only make the numbers below it smaller."""
        if row.position is None:
            return
        bracket = AGE_GROUP_BRACKET[row.age_group_code]
        brackets = ranks.setdefault(key, {})
        if bracket not in brackets or row.position > brackets[bracket]:
            brackets[bracket] = row.position

    def write_ranks(self, year, scopes):
        """Writes one season's national ranks for the (bracket, indoor)
        scopes whose files were loaded: every result of the season in a
        scope gets exactly the position its has.hr list gives it (NULL if
        that list doesn't show it). Only values that differ from what's
        stored are written, so an unchanged list costs no writes. Returns
        the number of rank values changed."""
        season_id = self.get_season_id(year)
        rows = self.conn.execute(f"""
            SELECT ra.race_id, ra.athlete_id, r.info IS NOT NULL, d.indoor,
                   {', '.join(f'ra.national_rank_{b}' for b in NATIONAL_BRACKETS)}
            FROM raceathlete ra
            JOIN race r ON r.id = ra.race_id
            JOIN discipline d ON d.id = r.discipline_id
            WHERE r.season_id = ?
        """, (season_id,)).fetchall()
        updates = {b: [] for b in NATIONAL_BRACKETS}
        for race_id, athlete_id, is_relay, indoor, *current in rows:
            wanted = (self.relay_ranks.get(race_id) if is_relay
                      else self.individual_ranks.get((race_id, athlete_id))) or {}
            for bracket, stored in zip(NATIONAL_BRACKETS, current):
                if (bracket, bool(indoor)) in scopes and wanted.get(bracket) != stored:
                    updates[bracket].append((wanted.get(bracket), race_id, athlete_id))
        for bracket, params in updates.items():
            if params:
                self.conn.executemany(
                    f'UPDATE raceathlete SET national_rank_{bracket} = ? '
                    'WHERE race_id = ? AND athlete_id = ?', params)
        self.individual_ranks, self.relay_ranks = {}, {}
        return sum(len(p) for p in updates.values())


def season_files(year_dir):
    """Season-table files in one year folder, sorted by name."""
    return sorted(
        p for p in year_dir.iterdir()
        if p.suffix.lower() in ('.html', '.htm', '.txt')
    )


def build(fresh=False, data_dir=DATA_DIR, schema=PROD_SCHEMA, only_year=None, only_files=None):
    """Loads every year folder in data_dir into `schema`.

    fresh=True wipes the schema first and runs SCHEMA_SQL; otherwise the
    existing data is kept and only new results are added. An incremental run
    on a database from an older schema version fails on missing columns, so
    use --fresh after schema changes.

    only_year: load just that year's folder (the weekly run); every other
    season is left as it is.

    only_files: with only_year, load just these file names from it (the
    weekly run passes the files has.hr changed, each with its other-gender
    twin: a (age group, indoor) pair's national ranks are rewritten from
    both files together, see Loader.write_ranks).

    --test passes the fixture folder and TEST_SCHEMA; nothing else differs."""
    print(f"Target: {db.describe(schema)}{' (fresh)' if fresh else ''}")
    db.prepare(schema, fresh=fresh)
    conn = db.connect(schema)
    is_new_db = not conn.table_exists('season')
    if is_new_db:
        conn.executescript(SCHEMA_SQL)
    conn.executescript(ENSURE_SQL)
    # Committed straight away: on Postgres "ALTER TABLE ... ADD COLUMN IF NOT
    # EXISTS" takes an exclusive lock even when the column exists, and held
    # until the build's final commit it would block the API's reads.
    conn.commit()
    loader = Loader(conn, clubs_dir=data_dir / 'klubovi')
    if not is_new_db:
        loader.load_existing_state()
    loader.seed_clubs()

    # Year folders only (skips klubovi/ and rekordi/), newest first.
    year_dirs = sorted(
        (p for p in data_dir.iterdir() if p.is_dir() and p.name.isdigit()),
        key=lambda p: int(p.name),
        reverse=True,
    )
    if only_year is not None:
        year_dirs = [p for p in year_dirs if int(p.name) == only_year]
        if not year_dirs:
            raise SystemExit(f"no {only_year} folder in {data_dir} -- run the downloader first")

    total_rows = 0
    for year_dir in year_dirs:
        year = int(year_dir.name)
        year_parsed = []
        paths = season_files(year_dir)
        if only_files is not None:
            missing = set(only_files) - {p.name for p in paths}
            if missing:
                raise SystemExit(f"not in {year_dir}: {', '.join(sorted(missing))}")
            paths = [p for p in paths if p.name in only_files]
        for path in paths:
            try:
                year_parsed.append((path, parse_file(path)))
            except ValueError as e:
                print(f"  WARN skip {path.name}: {e}")

        year_row_count = 0
        scopes = set()  # (bracket, indoor) whose lists were loaded
        for path, rows in year_parsed:
            for row in rows:
                loader.load_row(row)
                scopes.add((AGE_GROUP_BRACKET[row.age_group_code], bool(row.indoor)))
                year_row_count += 1
        changed = loader.write_ranks(year, scopes)
        total_rows += year_row_count
        print(f"{year}: loaded {year_row_count} rows from {len(year_parsed)} files, "
              f"{changed} national rank values changed")


    # A new data version tells the API (and browsers) to drop cached responses.
    conn.execute(
        "INSERT INTO build_info(key, value) VALUES ('data_version', ?) "
        "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S'),),
    )
    # One commit at the end: a crash mid-run leaves the database untouched.
    conn.commit()
    # Fresh planner statistics: without them a club-records query can take
    # seconds instead of a fraction of one.
    conn.execute('ANALYZE')
    conn.commit()

    print("\n--- Summary ---")
    for table in ('season', 'club', 'athlete', 'athlete_alias', 'clubathlete',
                  'discipline', 'wapoint', 'race', 'raceathlete', 'rank_snapshot'):
        count = conn.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
        print(f"{table}: {count}")
    print(f"total rows scanned: {total_rows}")
    print(f"new races inserted this run: {loader.new_race_count}")

    conn.close()


if __name__ == '__main__':
    import argparse
    import shutil
    parser = argparse.ArgumentParser()
    parser.add_argument('--fresh', action='store_true',
                         help='wipe the target database and rebuild from scratch '
                              'instead of the default incremental update (needed after a '
                              'schema change)')
    parser.add_argument('--current-season', action='store_true',
                         help="load only this calendar year's folder (incremental only); "
                              'same as --year <this year>')
    parser.add_argument('--year', type=int,
                         help="load only this year's folder (incremental only)")
    parser.add_argument('--files', nargs='+', metavar='NAME',
                         help='with --year: load only these files of that folder, e.g. '
                              'ssm26.html ssw26.html (the weekly run: the changed files and '
                              'their other-gender twins)')
    parser.add_argument('--test', action='store_true',
                         help='build the "test_build" SQLite database from the fixtures in '
                              'data/test_data/ instead of the real data')
    parser.add_argument('--test-week', type=int,
                         help='with --test: copy data/test_data/snapshots/week{N}_ssm26.html over '
                              'the fixture 2026/ssm26.html first, simulating week N of has.hr '
                              '(add more weekN files to simulate more weeks)')
    parser.add_argument('--test-list-weeks', action='store_true',
                         help='list the available test-week snapshots and exit')
    args = parser.parse_args()

    if args.test_list_weeks:
        weeks = sorted(
            int(re.findall(r'\d+', p.stem)[0])
            for p in TEST_SNAPSHOTS_DIR.glob('week*_ssm26.html')
        )
        print(f"Available test weeks: {weeks}" if weeks else "No test-week snapshots found.")
        raise SystemExit

    if args.current_season:
        args.year = datetime.now().year
    if args.year is not None and (args.fresh or args.test):
        parser.error('--year/--current-season only make sense for an incremental update of the '
                     'real data (a --fresh build needs every season)')
    if args.files and args.year is None:
        parser.error('--files requires --year')
    if args.test_week is not None and not args.test:
        parser.error('--test-week requires --test')
    if args.test and db.is_postgres():
        parser.error('--test only runs against local SQLite -- unset DATABASE_URL '
                     '(Postgres is production-only)')

    if args.test:
        if args.test_week is not None:
            src = TEST_SNAPSHOTS_DIR / f'week{args.test_week}_ssm26.html'
            if not src.exists():
                parser.error(
                    f"no snapshot file at {src} -- run --test-list-weeks to see what's available, "
                    f"or add this file yourself (same format as the other week*_ssm26.html files) "
                    f"to define a new week"
                )
            (TEST_DATA_DIR / '2026').mkdir(parents=True, exist_ok=True)
            dst = TEST_DATA_DIR / '2026' / 'ssm26.html'
            shutil.copyfile(src, dst)
            print(f"[test] copied {src.name} -> {dst}")
        build(fresh=args.fresh, data_dir=TEST_DATA_DIR, schema=TEST_SCHEMA)
    else:
        build(fresh=args.fresh, only_year=args.year, only_files=args.files)
