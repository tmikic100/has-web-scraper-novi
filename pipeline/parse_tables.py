"""Step 2 of the weekly update: turn has.hr's raw season-table files into
ParsedRow objects (one per result line). build_db.py loads them.

Entry points:
  parse_file(path)             one season table -> [ParsedRow]
  normalize_mark(text)         "1:02,15" -> 62.15 (seconds or metres)
  normalize_discipline_name()  has.hr's many spellings -> one discipline name
  parse_clubs_page(path)       club directory page -> [(code, name, city)]
  parse_records_page(path)     national record list -> [RecordRow]
                               (tools/check_records.py only)

File formats:
  - 2002 .txt and 2003-2005 .htm: <pre> text, birth as a 4-digit year.
  - 2006 onward .htm/.html: <pre> text, birth as DD.MM.YYYY.
  - 2002 TMIn02.htm / TWIn02.htm: an HTML <table> (senior indoor only),
    2-digit birth years -> parse_legacy_indoor_2002.

Lines are classified by what they contain, not by column position (column
widths drift and long names overflow):
  - starts with a mark and ends with a birth field  -> individual result
  - starts with a mark, no birth field              -> relay result
  - "Name SURNAME (YYYY), ..." right after a relay  -> that relay's runners
  - "Category / Gender - Event"                     -> new event section
  - a CONDITION_FLAG_PHRASES line (e.g. "vjetra / Wind assisted") -> the
    following results in the section keep their mark but are excluded from
    rankings and records (exclude_from_ranking)
  - anything else (rank markers, combined-event splits, banners) is skipped

Known typos in has.hr's tables are repaired in "Source-data repairs" below.
"""

import html
import re
from datetime import date
from dataclasses import dataclass, field
from pathlib import Path

from bs4 import BeautifulSoup

# Season-table file name: age group, sex (m/w), 2-digit year, optional "d"
# (dvorana = indoor). E.g. "ssm26.html" = senior men 2026 outdoor.
FILENAME_RE = re.compile(r'^(ss|ms|jj|mj|dd|md)(m|w)(\d{2})(d)?\.(html?|txt)$', re.IGNORECASE)

# "Croatian / English" phrases on a line of their own that mark the results
# below them as not counting for rankings (see module docstring). WIND also
# sets wind_assisted.
CONDITION_FLAG_PHRASES = {
    'WIND': ('vjetra', 'wind assisted'),
    'IRREGULAR_CONDITIONS': ('neregularni uvjeti', 'irregular conditions'),
    'NO_WIND_INFO': ('nema podataka o vjetru', 'no wind information'),
    'OUT_OF_STADIUM': ('izvan stadiona', 'out of stadium'),
}

AGE_GROUP_NAMES = {
    'ss': 'Seniori',
    'ms': 'Mlađi seniori',
    'jj': 'Juniori',
    'mj': 'Mlađi juniori',
    'dd': 'Kadeti',
    'md': 'Mlađi kadeti',
}

# ROW_RE: one individual result line.
#   mark      "10,49", "1:02,15", "1;10:31" (some 2010-2016 files use ";" as
#             the hour separator), or a distance with its unit for the hour
#             runs ("17129m", "238,032km")
#   wind      optional, also in has.hr's typo forms ("+1.3", "-0:9", "*0,9")
#   birth     DD.MM.YYYY, or a 4-digit year in older files
#   date      combined events give a range ("11/12.10.2003",
#             "30.04./01.05.2005", "22-23.01.2005"); DATE_RANGE_PREFIX skips
#             the first day so the last day is the result's date, as on
#             has.hr's record lists.
DATE_RANGE_PREFIX = r'(?:\d{2}(?:\.\d{2})?\.?[/-])?'

# A long name can run straight into a full birth date with no space
# ("Tončica VUČEMILOVIĆ ŠIMUNOV04.05.2011"), hence `\s*` before a
# DD.MM.YYYY birth; a bare 4-digit birth year still needs a space.
ROW_RE = re.compile(rf'''
    ^\s*
    (?P<mark>[\d,:;]+(?:km|m)?)
    \s+
    (?:(?P<wind>[*+-]?\d[,.:]\d\d?|-)\s+)?
    (?P<name>.+?)
    (?:\s*(?<![\d.])(?P<birth>\d{{2}}\.\d{{2}}\.\d{{4}})|\s+(?P<birth_year>\d{{4}}))
    \s+
    (?P<club>\S+)
    \s+
    (?P<location>.*?)
    \s*
    {DATE_RANGE_PREFIX}(?P<date>\d{{2}}\.\d{{2}}\.\d{{4}})
    \s*$
''', re.VERBOSE)

# The 2002 files' combined events put the club before the birth year:
# "5.430   Saša Ogrizović   KR    1984 Maribor   02.06.2002".
ROW_CLUB_FIRST_RE = re.compile(rf'''
    ^\s*
    (?P<mark>[\d,:;]+)
    \s+
    (?P<name>.+?)
    \s+
    (?P<club>[A-ZČĆŽŠĐ]{{1,5}})
    \s+
    (?P<birth_year>(?:19|20)\d{{2}})
    \s+
    (?P<location>.*?)
    \s*
    {DATE_RANGE_PREFIX}(?P<date>\d{{2}}\.\d{{2}}\.\d{{4}})
    \s*$
''', re.VERBOSE)

# One relay result line: mark, team, venue, date. Team and venue are told
# apart by the 2+ spaces between them (both can contain single spaces).
RELAY_RE = re.compile(rf'''
    ^\s*
    (?P<mark>[\d,:;]+)
    \s+
    (?P<team>.+?)
    \s{{2,}}
    (?P<location>.*?)
    \s*
    {DATE_RANGE_PREFIX}(?P<date>\d{{2}}\.\d{{2}}\.\d{{4}})
    \s*$
''', re.VERBOSE)

# Matches one "Name SURNAME (YYYY)" chunk from a relay's leg-runner sub-line,
# e.g. "Ivan Horvat (1998)" -> captures "Ivan Horvat" and "1998" separately.
RELAY_LEG_RE = re.compile(r'([^,()]+?)\s*\((\d{4})\)')

# Matches a standalone "(10)" style rank marker line, which carries no real
# data and should just be skipped.
RANK_MARKER_RE = re.compile(r'^\s*\(\s*\d+\s*\)\s*$')

# Matches any HTML tag (e.g. "<b>", "</font>") so it can be stripped out,
# leaving just the tag's text content.
TAG_RE = re.compile(r'<[^>]+>')


def match_condition_flag(lower_line):
    """The CONDITION_FLAG_PHRASES key this (lowercased) line matches, or None."""
    for name, (cro, eng) in CONDITION_FLAG_PHRASES.items():
        if cro in lower_line or eng in lower_line:
            return name
    return None


@dataclass
class ParsedRow:
    age_group_code: str
    age_group_name: str
    gender: str
    indoor: bool
    year: int
    discipline: str
    rank: int | None
    mark_raw: str
    wind: str | None
    wind_assisted: bool
    exclude_from_ranking: bool
    is_relay: bool
    name: str | None
    birth_year: int | None
    birth_date: str | None
    club_code: str | None
    relay_team_name: str | None
    location: str
    perf_date: str | None
    source_file: str
    relay_legs: list = field(default_factory=list)  # list of (name, birth_year)
    # Combined events only: the version label (see combined_version_label),
    # None for the senior version and for every other event.
    combined_version: str | None = None
    # The line's place in its has.hr list (one event section of one age-group
    # table): its rank number, with equal marks sharing the first one's
    # number (1, 2, 2, 4). None for unranked lines. See number_positions.
    position: int | None = None


def number_positions(rows):
    """Sets each ranked row's position: its number in its list as has.hr
    lists it (rank restarts at 1 for every list), equal marks sharing the
    first one's number. The national ranks are exactly these numbers."""
    prev_position = prev_value = None
    for row in rows:
        if row.rank is None:
            continue
        value = normalize_mark(row.mark_raw)
        if row.rank > 1 and value is not None and value == prev_value:
            row.position = prev_position
        else:
            row.position = row.rank
        prev_position, prev_value = row.position, value
    return rows


def _to_iso(date_str):
    """"DD.MM.YYYY" as printed by has.hr -> ISO "YYYY-MM-DD", or None for an
    impossible date (has.hr typos like "22.40.1990", which Postgres rejects)."""
    if not date_str:
        return None
    day, month, year = date_str.split('.')
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return None

def _infer_century(two_digit_year, file_year):
    """Guesses the full year from a 2-digit year (only used by the 2002
    legacy indoor file, which prints birth years as e.g. "85" instead of
    "1985"). Anything up to the file's own 2-digit year is assumed to be a
    2000s birth year (a competitor can't be born after the file's own
    season); anything higher is assumed to be 1900s."""
    threshold = file_year % 100
    yy = int(two_digit_year)
    return 2000 + yy if yy <= threshold else 1900 + yy


def _parse_birth(birth_raw, file_year):
    """Handles both birth-field formats: a bare 4-digit year (older files)
    or a full DD.MM.YYYY date (newer files). Always returns a
    (birth_year, birth_date_or_None) pair, so callers don't need to know
    which format the source file actually used."""
    if len(birth_raw) == 4:
        return int(birth_raw), None
    day, month, year = birth_raw.split('.')
    return int(year), _to_iso(birth_raw)


def normalize_mark(mark_raw):
    """Converts has.hr's Croatian-formatted mark text (comma as decimal
    separator, "M:SS,ss" for timed events) into a plain float, or None if it
    can't be parsed. E.g. "10,49" -> 10.49, "1:02,15" -> 62.15."""
    if mark_raw is None:
        return None
    # Hour runs give a distance with its unit ("17129m", "238,032km").
    # "km" is checked first since it also ends in "m".
    for suffix in ('km', 'm'):
        if mark_raw.endswith(suffix):
            mark_raw = mark_raw[:-len(suffix)]
            break
    # A handful of 2010-2016 season files write the hour separator in
    # hour-plus times as ";" instead of ":" (e.g. "1;10:31"). Treat it as
    # the same separator -- see the ROW_RE comment above.
    mark_raw = mark_raw.replace(';', ':')
    if ':' in mark_raw:
        # "M:SS,ss" or "H:MM:SS,ss" -> seconds.
        parts = mark_raw.split(':')
        try:
            seconds = float(parts[-1].replace(',', '.'))
            for i, part in enumerate(reversed(parts[:-1])):
                seconds += int(part) * (60 ** (i + 1))
            return seconds
        except ValueError:
            return None
    if ',' in mark_raw:
        try:
            return float(mark_raw.replace(',', '.'))
        except ValueError:
            return None
    try:
        return float(mark_raw)
    except ValueError:
        return None


# --- Discipline names --------------------------------------------------------
# has.hr spelled the same event many ways over the years: bilingual
# "Croatian / English" names where the English side drifted, thousands
# written with a dot ("1.000 m"), relays without their "m". The aliases below
# fix one-off spellings before the general normalization. Genuinely
# different specs (other hurdle heights, implement weights) are NOT merged:
# two spellings were only merged when they never occur in the same age group
# in the same year.
DISCIPLINE_RAW_ALIASES = {
    '300 m pr.(76,2) / 300 m H.(76,2)':
        '300 m prepone (h=0,762m) / 300 m Hurdles (h=0,762m)',
    '100 m p.(76,2)D / 100 m H.(76,2)G':
        '100 m prepone (h=0,762m) / 100 m Hurdles (h=0,762m)',
    '100 m prepone (h=0,762m/d=8,5m / 100 m Hurdles (h=0,762m/d=8,5)':
        '100 m prepone (h=0,762m/d=8,5m) / 100 m Hurdles (h=0,762m/d=8,5m)',
    '100 m prepone (h=0,762m/d=8,5m / 100 m Hurdles (h=0,762m/d=8,5m)':
        '100 m prepone (h=0,762m/d=8,5m) / 100 m Hurdles (h=0,762m/d=8,5m)',

    # Hurdle heights were written "0,76m" (2002-2005), then "h=76,2", then
    # "h=0,762m" (from ~2006): the same height, each spelling in the years
    # just before the next. Pairs that do overlap in a year are real distinct
    # specs and stay apart (dd 100mH d=8m vs d=8,25m; jj 110mH h=1,067m vs
    # h=0,990m). Not merged into the later "h=..m/d=..m" names, since that
    # would claim a first-hurdle distance nobody recorded.
    '100 m prepone (0,76m) / 100 m Hurdles (0,76m)':
        '100 m prepone (h=0,762m) / 100 m Hurdles (h=0,762m)',
    '100 m prepone (0,76m) / 100 m Hurdles (0,76m) (Ručno mjerenje / Hand timing)':
        '100 m prepone (h=0,762m) / 100 m Hurdles (h=0,762m)',
    '100 m prepone(h=76,2) / 100 m Hurdles(H=76,2)':
        '100 m prepone (h=0,762m) / 100 m Hurdles (h=0,762m)',
    '100 m prepone (h=76,2) / 100 m Hurdles (h=76,2)':
        '100 m prepone (h=0,762m) / 100 m Hurdles (h=0,762m)',
    '100 m prepone (0,84m) / 100 m Hurdles (0,84m)':
        '100 m prepone (h=0,840m) / 100 m Hurdles (h=0,840m)',
    '100 m prepone (0,84m) / 100 m Hurdles (0,84m) (Ručno mjerenje / Hand timing)':
        '100 m prepone (h=0,840m) / 100 m Hurdles (h=0,840m)',
    '100 m prepone(h=84,0) / 100 m Hurdles(h=84,0)':
        '100 m prepone (h=0,840m) / 100 m Hurdles (h=0,840m)',
    '100 m prepone (h=84,0) / 100 m Hurdles (h=84,0)':
        '100 m prepone (h=0,840m) / 100 m Hurdles (h=0,840m)',
    '300 m prepone (0,76m) / 300 m Hurdles (0,76m)':
        '300 m prepone (h=0,762m) / 300 m Hurdles (h=0,762m)',
    '300 m prepone (0,76m) / 300 m Hurdles (0,76m) (Ručno mjerenje / Hand timing)':
        '300 m prepone (h=0,762m) / 300 m Hurdles (h=0,762m)',
    '300 m prepone(h=76,2) / 300 m Hurdles(H=76,2)':
        '300 m prepone (h=0,762m) / 300 m Hurdles (h=0,762m)',
    '300 m prepone(h=76,2) / 300 m Hurdles(h=76,2)':
        '300 m prepone (h=0,762m) / 300 m Hurdles (h=0,762m)',
    '300 m prepone (h=76,2) / 300 m Hurdles (h=76,2)':
        '300 m prepone (h=0,762m) / 300 m Hurdles (h=0,762m)',
    '300 m prepone (0,84m) / 300 m Hurdles (0,84m)':
        '300 m prepone (h=0,840m) / 300 m Hurdles (h=0,840m)',
    '300 m prepone (0,84m) / 300 m Hurdles (0,84m) (Ručno mjerenje / Hand timing)':
        '300 m prepone (h=0,840m) / 300 m Hurdles (h=0,840m)',
    '300 m prepone (h=84,0) / 300 m Hurdles (h=84,0)':
        '300 m prepone (h=0,840m) / 300 m Hurdles (h=0,840m)',
    '300 m prepone (h=84,0) / 300 m Hurdles(h=84,0)':
        '300 m prepone (h=0,840m) / 300 m Hurdles (h=0,840m)',
    '400 m prepone (0,84m) / 400 m Hurdles (0,84m)':
        '400 m prepone (h=0,840m) / 400 m Hurdles (h=0,840m)',
    '400 m prepone (h=84,0) / 400 m Hurdles (h=84,0)':
        '400 m prepone (h=0,840m) / 400 m Hurdles (h=0,840m)',
    '400 m prepone(h=84,0) / 400 m Hurdles(h=84,0)':
        '400 m prepone (h=0,840m) / 400 m Hurdles (h=0,840m)',
    '110 m prepone (0,91m) / 110 m Hurdles (0,91m)':
        '110 m prepone (h=0,914m) / 110 m Hurdles (h=0,914m)',
    '110 m prepone (h=91,4) / 110 m Hurdles (h=91,4)':
        '110 m prepone (h=0,914m) / 110 m Hurdles (h=0,914m)',
    '110 m prepone(h=91,4) / 110 m Hurdles(h=91,4)':
        '110 m prepone (h=0,914m) / 110 m Hurdles (h=0,914m)',
    # 990mm vs 991mm is a rounding tweak to the same jj/110mH women's height,
    # not a different spec -- non-overlapping years (2006-2008 vs 2009-2026).
    '110 m prepone (h=0,990m) / 110 m Hurdles (h=0,990m)':
        '110 m prepone (h=0,991m) / 110 m Hurdles (h=0,991m)',
}

# The dd (U16) 2008 file wrote plain "60 m prepone" for the h=0,762m/d=8m
# race every other year names in full. The same plain text in jj is a
# different, long-running event, so this is keyed by age group too.
_AGE_GROUP_DISCIPLINE_OVERRIDES = {
    ('60 m prepone', 'dd'): '60 m prepone (h=0,762m/d=8m)',
}


def _split_croatian_side(raw):
    """Splits off the Croatian (left) side at the '/' that separates the bilingual name --
    NOT any '/' nested inside a parenthetical annotation like '(h=0,762m/d=8,25m)'."""
    # Track bracket depth so only a top-level "/" splits.
    depth = 0
    for i, ch in enumerate(raw):
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        elif ch == '/' and depth == 0:
            return raw[:i].strip()
    return raw.strip()


def _canonicalize_hd_annotation(match):
    """re.sub callback: rebuilds "(h=X/d=Y)" with "m" on both numbers."""
    return f'(h={match.group(1)}m/d={match.group(2)}m)'


def normalize_discipline_name(raw, age_group_code=None):
    """has.hr's raw event name -> the canonical Croatian name stored in
    discipline.name."""
    override = _AGE_GROUP_DISCIPLINE_OVERRIDES.get((raw, age_group_code))
    if override:
        return override

    raw = DISCIPLINE_RAW_ALIASES.get(raw, raw)
    name = _split_croatian_side(raw)
    name = re.sub(r'\s+', ' ', name).strip()
    # Thousands dot: "1.000 m" -> "1000 m" (decimals use a comma).
    name = re.sub(r'(?<=\d)\.(?=\d{3}\b)', '', name)
    # relay compounds: "4 x 200" / "4 x 200 m" -> "4x200m"
    if re.match(r'^\d+(\s*x\s*\d+)+', name, re.IGNORECASE) or re.match(r'^[\d-]+\s*m?$', name):
        name = re.sub(r'\s*x\s*', 'x', name, flags=re.IGNORECASE)
        name = re.sub(r'(\d)\s+m\b', r'\1m', name)
        if re.search(r'\d$', name):
            name += 'm'
    # Hurdle "(h=../d=..)" annotation: only the "m" suffixes are normalized;
    # different d= values are real distinct specs.
    name = re.sub(r'\(h=([\d,]+)m?/d=([\d,]+)m?\)', _canonicalize_hd_annotation, name)
    return name


def _resolve_club(club, location):
    """Some rows (mostly international meets) have no club column, so
    ROW_RE takes the first word of the venue as the club and leaves the venue
    empty ("1,88  Ana Šimić  05.05.1990  Belem  06.05.2012"). Real club codes
    are all uppercase: a non-uppercase club with an empty venue is moved back
    to the venue and the athlete becomes IND (unattached)."""
    if location == '' and club and not club.isupper():
        return 'IND', club
    return club, location


# An event header's category half on a line of its own, with no event:
# "Mlađe juniorke / Junior Women U18".
CATEGORY_ONLY_RE = re.compile(r'^[^\d-][^-]*/[^-]*\b(Women|Men|Girls|Boys|Mixed)\b[^-]*$')


def _parse_header(line):
    """Parses an event-header line like "Women / Seniori - 100 m" into
    (category_label, gender_code, discipline_raw_name), or returns None if
    the line doesn't look like a header at all (no " - " separator)."""
    if ' - ' not in line:
        return None
    left, discipline = line.split(' - ', 1)
    discipline = discipline.strip()
    if 'Women' in left or 'Girls' in left:
        gender = 'F'
    elif 'Mixed' in left:
        gender = 'X'
    elif 'Men' in left or 'Boys' in left:
        gender = 'M'
    else:
        gender = None
    category_label = left.split('/')[0].strip()
    return category_label, gender, discipline


def _iter_plain_lines(path):
    """Plain-text lines of a <pre>-era file, tags stripped."""
    # has.hr serves these files in cp1250, not UTF-8.
    raw = path.read_bytes().decode('cp1250', errors='replace')
    if '<pre>' in raw.lower():
        soup = BeautifulSoup(raw, 'html.parser')
        pre = soup.find('pre')
        text = pre.get_text('\n') if pre else soup.get_text('\n')
    else:
        text = TAG_RE.sub('', raw)
    for line in text.split('\n'):
        yield line


# --- Source-data repairs ----------------------------------------------------
# Typos in has.hr's own season tables, found with tools/check_records.py
# (comparing our records with has.hr's national record lists).

# Combined-event scores before 2017 use a thousands dot, sometimes with a
# wind-assisted "W"/"w" suffix: "5.141", "4.047w".
COMBINED_POINTS_RE = re.compile(r'^(\s*)(\d{1,2})\.(\d{3})([wW]?)(?=\s)')
# A dot typed in place of a time separator: "2.20,61" (2:20,61),
# "11.31,30" (11:31,30) and "1:08.70" (1:08,70).
DOT_MINUTES_RE = re.compile(r'^(\s*)(\d{1,2})\.(\d{2},\d{1,2})(?=\s)')
DOT_DECIMAL_RE = re.compile(r'^(\s*)(\d{1,2}:\d{2})\.(\d{1,2})(?=\s)')


def _repair_result_line(line):
    """Rewrites the mark at the start of a result line into the usual
    "1:23,45"/"6421" form. Returns (line, is_combined_score,
    wind_assisted_suffix)."""
    m = COMBINED_POINTS_RE.match(line)
    if m:
        return f'{m[1]}{m[2]}{m[3]}' + line[m.end():], True, bool(m[4])
    line = DOT_MINUTES_RE.sub(r'\1\2:\3', line, count=1)
    line = DOT_DECIMAL_RE.sub(r'\1\2,\3', line, count=1)
    return line, False, False


# Road races of 5 km and longer are timed in hours: "1:16,51" in a half
# marathon is a typo for 1:16:51 (a comma typed for the second colon).
LONG_ROAD_RE = re.compile(r'maraton|\b(\d+)\s*km\b', re.IGNORECASE)
COMMA_FOR_COLON_RE = re.compile(r'^(\d{1,2}):(\d{2}),(\d{2})$')


def _clean_wind(wind):
    """Wind as has.hr usually writes it ("+1,3"), from its typos: "+1.3",
    "-0:9", "0,00", "*0,0", "-" (none) -- which would otherwise end up in the name."""
    if wind is None or wind == '-':
        return None
    wind = wind.lstrip('*').replace('.', ',').replace(':', ',')
    return re.sub(r',(\d)0$', r',\g<1>', wind)


def _repair_road_mark(discipline, mark):
    m = LONG_ROAD_RE.search(discipline or '')
    if m and (m[1] is None or int(m[1]) >= 5):
        return COMMA_FOR_COLON_RE.sub(r'\1:\2:\3', mark)
    return mark


# Single results that has.hr's season tables list but its own record lists
# reject, being impossible as printed: kept, but excluded from records and
# rankings. Keyed by (season, athlete name, mark).
SOURCE_ERRORS = {
    # A 10-year-old (born 1998, per every later relay he ran) in 7,56.
    (2008, 'Lovro Galović', '7,56'),
    # 1,5 m beyond the national U18 record, never approached again.
    (2019, 'Adriana Vilagoš', '62,65'),
}

# Marks the season tables print differently from has.hr's own national
# record list, which is taken as right. (season, athlete name, mark) -> mark.
SOURCE_MARK_FIXES = {
    (2024, 'Dejan RADANAC', '158,244km'): '158,224km',  # 12 sati
}

# Relays: total distance from the event name ("4x100m" -> 400,
# "100-200-300-400m" -> 1000), and the pace range (seconds per metre)
# a real relay of any age lands in -- world-record 4x100 is ~0.092 s/m, a
# slow U12 4x60 ~0.2 s/m. Outside it the table filed the result under the
# wrong relay (e.g. 2020's mixed 4x200 also listed as a 4x100 in 2:05,90).
RELAY_PACE_RANGE = (0.088, 0.25)
# From 1000 m up even the world records average over 0.1 s/m (4x400 ~0.109):
# catches e.g. a 1000 m medley relay (2:56,17) also listed as a 2000 m
# "600-200-400-800 m" relay.
LONG_RELAY_MIN_PACE = (1000, 0.1)


def relay_distance(discipline):
    name = _split_croatian_side(discipline or '')
    m = re.match(r'^(\d+)\s*x\s*(\d+)\s*x\s*(\d+)\s*m', name, re.IGNORECASE)  # 2 x 2 x 400 m
    if m:
        return int(m[1]) * int(m[2]) * int(m[3])
    m = re.match(r'^(\d+)\s*x\s*(\d+)\s*m', name, re.IGNORECASE)
    if m:
        return int(m[1]) * int(m[2])
    m = re.match(r'^(\d+(?:-\d+)+)\s*m', name)
    if m:
        return sum(int(leg) for leg in m[1].split('-'))
    return None


def implausible_relay(discipline, mark_raw):
    distance, value = relay_distance(discipline), normalize_mark(mark_raw)
    if not distance or not value:
        return False
    low, high = RELAY_PACE_RANGE
    if distance >= LONG_RELAY_MIN_PACE[0]:
        low = LONG_RELAY_MIN_PACE[1]
    return not low <= value / distance <= high


# --- Combined-event versions -------------------------------------------------
# The same name ("Sedmoboj") covers different event sets and implements per
# age group (has.hr's record lists number them "Sedmoboj (1)", "(2)"...).
# From 2017 (and for youth groups often earlier) each section gives its
# version on the line(s) under the header:
#   "(100m pr./H-0,762m, vis/HJ, kugla/SP-3kg, 200m,"
#   " dalj/LJ, koplje/JT-500g, 800m)"
# That becomes part of the discipline name -- "Sedmoboj (100m pr. 0,762m,
# vis, kugla 3kg, 200m, dalj, koplje 500g, 800m)" -- so a youth version
# never competes with the senior one for a record. Senior implements (the
# composition lists no weights/heights) keep the plain name.
COMBINED_EVENT_RE = re.compile(r'^\s*\S*boj\b', re.IGNORECASE)
COMBINED_NAME_FIXES = [
    (re.compile(r'\s*\((?:kadeti|kadetkinje|ml\.\s*juniori|ml\.\s*juniorke)\)', re.IGNORECASE), ''),
    (re.compile(r'-kad\.'), ''),
    (re.compile(r'^Osmeroboj'), 'Osmoboj'),
]
SENIOR_IMPLEMENTS = {
    'M': {'7,26kg', '1,067m', '2kg', '800g'},
    'F': {'4kg', '0,84m', '0,840m', '1kg', '600g'},
}
# Sections printed without a version line, before has.hr added them. Senior,
# U23 and U20 files without one use senior implements (plain name); these
# youth events take the version the same age group used in the next years.
COMBINED_DEFAULT_VERSIONS = {
    ('dd', 'M', False, 'Troboj'): '(100m, dalj/LJ, kugla/SP-4kg)',
    ('dd', 'F', False, 'Troboj'): '(100m, dalj/LJ, kugla/SP-3kg)',
    ('mj', 'M', False, 'Sedmoboj'): '(100m, dalj/LJ, kugla/SP-5kg, vis/HJ, 110m pr./H-0,914m, koplje/JT-600g, 1000m)',
    ('mj', 'F', False, 'Petoboj'): '(100m pr./H-0,762m, vis/HJ, 100m, kugla/SP-3kg, 800m)',
}


def combined_event_name(discipline):
    """Base Croatian name of a combined event header ("Šestoboj (kadeti) /
    Hexathlon" -> "Šestoboj"), or None for any other event."""
    name = _split_croatian_side(discipline or '')
    if not COMBINED_EVENT_RE.match(name):
        return None
    for pattern, replacement in COMBINED_NAME_FIXES:
        name = pattern.sub(replacement, name)
    return name.strip()


def combined_version_label(composition, gender):
    """"(60m, dalj/LJ, kugla/SP-3kg, ...)" -> "60m, dalj, kugla 3kg, ...",
    or None when it's the senior version."""
    # Split on list commas only -- not decimal ones ("0,914m", "8,25m").
    items = [i.strip() for i in re.split(r',(?!\d)', composition.strip().strip('()')) if i.strip()]
    labels, specs = [], []
    for item in items:
        croatian, _, english = item.partition('/')
        croatian = croatian.strip()
        spec = None
        # The implement spec sits after a "-" in the English half
        # ("SP-3kg", "H-0,762m-d=8m") or the only half ("vortex-130g").
        for side in (english, croatian):
            m = re.search(r'-(\d+(?:,\d+)?(?:kg|g|m))\b', side)
            if m:
                spec = m[1]
                if side is croatian:
                    croatian = croatian[:m.start()]
                break
        specs += [spec] if spec else []
        labels.append(f'{croatian} {spec}' if spec else croatian)
    if not specs or set(specs) <= SENIOR_IMPLEMENTS.get(gender, set()):
        return None
    return ', '.join(labels)


def parse_standard_file(path):
    """Parses a regular-era file (2002 .txt through 2026 .html/.htm)."""
    filename = path.name
    m = FILENAME_RE.match(filename)
    if not m:
        raise ValueError(f"Unrecognized filename pattern: {filename}")
    age_group_code, file_gender, _yy, indoor_flag, _ext = m.groups()
    file_gender = 'F' if file_gender.lower() == 'w' else 'M'
    indoor = bool(indoor_flag)
    year = int(path.parent.name)  # the file lives in tablice_sezone/<year>/

    rows = []
    # Parsing state, updated by header and condition-flag lines as we walk
    # down the file.
    category_label = AGE_GROUP_NAMES[age_group_code]
    gender = file_gender
    discipline = None
    rank = 0
    wind_assisted = False
    excluded = False
    last_relay_row = None  # the most recently appended relay ParsedRow, if any
    pending_category = None
    combined_base = None        # "Sedmoboj" etc. while in a combined-event section
    combined_version = None
    awaiting_composition = False
    composition = None
    section = 0             # counts event headers
    relay_sections = {}     # section -> [(index in rows, implausible pace)]

    for raw_line in _iter_plain_lines(path):
        line = raw_line.rstrip()  # drop trailing whitespace/newline only
        if not line.strip():
            continue  # blank line

        if RANK_MARKER_RE.match(line):
            continue  # a standalone "(10)" marker, no data here

        # A combined event's version line(s) right under its header (see
        # combined_version_label). A continuation line can start with a
        # digit ("100m pr./H-0,84m, ..."), so this runs before anything else.
        if awaiting_composition:
            if composition is None and line.strip().startswith('('):
                composition = ''
            if composition is not None:
                composition += ' ' + line.strip()
                if composition.count('(') <= composition.count(')'):
                    combined_version = combined_version_label(composition, gender)
                    awaiting_composition = False
                continue
            awaiting_composition = False

        line, combined_score, points_wind = _repair_result_line(line)
        header = None
        first_token = line.strip().split(None, 1)[0]
        starts_numeric = bool(re.match(r'^[\d,:;]+(?:km|m)?$', first_token))

        if not starts_numeric and ' - ' in line:
            header = _parse_header(line)
        elif pending_category is not None:
            # Second half of a header split over two lines (see below) --
            # may itself start with a digit ("100 m prepone...").
            header = _parse_header(f'{pending_category} - {line.strip()}')
        pending_category = None

        if not starts_numeric and header is None and CATEGORY_ONLY_RE.match(line.strip()):
            # A few files (e.g. 2003/mjw03.htm) put the category and the
            # event on separate lines: "Mlađe juniorke / Junior Women U18"
            # followed by "100 m prepone(h=76,2) / 100 m Hurdles(h=76,2)".
            pending_category = line.strip()
            continue

        if header is not None:
            # A new event section started -- reset all the per-event state
            # that shouldn't carry over from the previous discipline.
            category_label, header_gender, discipline = header
            gender = header_gender or file_gender
            rank = 0
            wind_assisted = False
            excluded = False
            last_relay_row = None
            section += 1
            combined_base = combined_event_name(discipline)
            combined_version = None
            composition = None
            awaiting_composition = combined_base is not None
            if combined_base is not None:
                default = COMBINED_DEFAULT_VERSIONS.get((age_group_code, gender, indoor, combined_base))
                combined_version = combined_version_label(default, gender) if default else None
            continue

        if not starts_numeric:
            lower = line.lower()
            flag = match_condition_flag(lower)
            if flag is not None:
                if flag == 'WIND':
                    wind_assisted = True
                excluded = True
                rank = 0
                continue
            # Not a header, not a condition flag -- check whether this is a
            # relay leg-runner sub-line instead (only meaningful right after
            # a relay result row, hence checking last_relay_row is set).
            leg_matches = RELAY_LEG_RE.findall(line)
            if leg_matches and last_relay_row is not None:
                for leg_name, leg_year in leg_matches:
                    last_relay_row.relay_legs.append((leg_name.strip(), int(leg_year)))
            continue

        if discipline is None:
            # A numeric-looking line before we've seen any event header at
            # all -- shouldn't normally happen, but skip defensively rather
            # than crash on it.
            continue

        if combined_score and combined_base is None:
            # A "3.926"-style combined-event score outside a combined-event
            # section: has.hr dropped the section's header (2008/msw08.htm's
            # U23 heptathlon follows straight on from the hammer), so there's
            # no telling which event it belongs to.
            last_relay_row = None
            continue

        row_match = ROW_RE.match(line)
        if row_match is None and combined_base is not None:
            row_match = ROW_CLUB_FIRST_RE.match(line)
        if row_match:
            gd = row_match.groupdict()  # {'mark': ..., 'wind': ..., 'name': ..., ...}
            birth_year, birth_date = _parse_birth(gd.get('birth') or gd['birth_year'], year)
            name = gd['name'].strip()
            mark = _repair_road_mark(discipline, gd['mark'].replace(';', ':'))
            mark = SOURCE_MARK_FIXES.get((year, name, mark), mark)
            row_excluded = excluded or points_wind or (year, name, mark) in SOURCE_ERRORS
            # Excluded results don't take up a rank number.
            rank += 0 if row_excluded else 1
            club_code, location = _resolve_club(gd['club'], gd['location'].strip())
            rows.append(ParsedRow(
                age_group_code=age_group_code,
                age_group_name=category_label,
                gender=gender,
                indoor=indoor,
                year=year,
                discipline=discipline,
                rank=None if row_excluded else rank,
                mark_raw=mark,
                wind=_clean_wind(gd.get('wind')),
                wind_assisted=wind_assisted or points_wind,
                exclude_from_ranking=row_excluded,
                is_relay=False,
                name=name,
                birth_year=birth_year,
                birth_date=birth_date,
                club_code=club_code,
                relay_team_name=None,
                location=location,
                perf_date=_to_iso(gd['date']),
                source_file=str(path),
                combined_version=combined_version,
            ))
            last_relay_row = None
            continue

        relay_match = RELAY_RE.match(line)
        if relay_match:
            relay_sections.setdefault(section, []).append(
                (len(rows), implausible_relay(discipline, relay_match['mark'])))
            gd = relay_match.groupdict()
            rank += 0 if excluded else 1
            new_row = ParsedRow(
                age_group_code=age_group_code,
                age_group_name=category_label,
                gender=gender,
                indoor=indoor,
                year=year,
                discipline=discipline,
                rank=None if excluded else rank,
                mark_raw=gd['mark'].replace(';', ':'),
                wind=None,
                wind_assisted=wind_assisted,
                exclude_from_ranking=excluded,
                is_relay=True,
                name=None,
                birth_year=None,
                birth_date=None,
                club_code=None,
                relay_team_name=gd['team'].strip(),
                location=gd['location'].strip(),
                perf_date=_to_iso(gd['date']),
                source_file=str(path),
            )
            rows.append(new_row)
            # Remember this row so the NEXT line, if it turns out to be a
            # leg-runner sub-line, knows which relay result to attach to.
            last_relay_row = new_row
            continue

        # unrecognized data-ish line (e.g. decathlon per-discipline splits) -- skip
        last_relay_row = None

    # Relays filed under the wrong relay event (see RELAY_PACE_RANGE): when
    # most of a section is impossible for its event the whole section is
    # mislabelled (2020-2022 U14 tables print the 1000 m medley relay as
    # "600-200-400-800 m"), so all of it goes, not just the impossible
    # rows. The same results are listed under the right event in the next
    # age group's table.
    dropped = set()
    for entries in relay_sections.values():
        bad = [index for index, implausible in entries if implausible]
        if len(bad) * 2 > len(entries):
            dropped.update(index for index, _ in entries)
        else:
            dropped.update(bad)
    return [row for index, row in enumerate(rows) if index not in dropped]


def parse_legacy_indoor_2002(path, gender):
    """Parses the 2002 TMIn02.htm / TWIn02.htm legacy raw-<table> indoor files (seniors only)."""
    raw = path.read_bytes().decode('cp1250', errors='replace')
    soup = BeautifulSoup(raw, 'html.parser')
    year = 2002
    rows = []
    discipline = None
    rank = 0

    # Unlike the <pre>-text files, this legacy format is a real HTML
    # <table>, so we walk it row by row (<tr>) and cell by cell (<td>)
    # instead of regex-matching plain text lines.
    for tr in soup.find_all('tr'):
        cells = [td.get_text(' ', strip=True) for td in tr.find_all('td')]
        if not cells:
            continue
        if len(cells) == 1:
            # A single-cell row is a section/discipline heading (or a
            # "Rezultat..." column-header row we want to ignore).
            text = cells[0]
            if text and not text.lower().startswith('rezultat'):
                discipline = re.sub(r'\s+', ' ', text).strip()
                rank = 0
            continue
        if len(cells) < 6:
            continue
        # Unpack exactly the first 6 cells by position (this legacy table
        # layout is fixed-column, unlike the newer files).
        mark, name, born, club, venue, date = cells[:6]
        if mark.lower().startswith('rezultat') or born.lower().startswith('ro'):
            continue
        if not re.match(r'^[\d,:]+$', mark):
            continue
        if discipline is None:
            continue
        birth_year = _infer_century(born, year) if born.strip().isdigit() else None
        rank += 1
        club_code = club.strip() or 'IND'
        rows.append(ParsedRow(
            age_group_code='ss',
            age_group_name=AGE_GROUP_NAMES['ss'],
            gender=gender,
            indoor=True,
            year=year,
            discipline=discipline,
            rank=rank,
            mark_raw=mark,
            wind=None,
            wind_assisted=False,
            exclude_from_ranking=False,
            is_relay=False,
            name=re.sub(r'\s+', ' ', name).strip(),
            birth_year=birth_year,
            birth_date=None,
            club_code=club_code,
            relay_team_name=None,
            location=venue.strip(),
            perf_date=_to_iso(date.strip()) if re.match(r'^\d{2}\.\d{2}\.\d{4}$', date.strip()) else None,
            source_file=str(path),
        ))

    return rows


def parse_file(path):
    """Entry point used by build_db.py: dispatches to the right parser based
    on the filename, so callers don't need to know about the legacy-2002
    special case themselves."""
    path = Path(path)
    if path.name == 'TMIn02.htm':
        return number_positions(parse_legacy_indoor_2002(path, 'M'))
    if path.name == 'TWIn02.htm':
        return number_positions(parse_legacy_indoor_2002(path, 'F'))
    return number_positions(parse_standard_file(path))


# --- National record lists (rekordi) ----------------------------------------
# has.hr's national record lists (downloader.download_records ->
# data/tablice_sezone/rekordi/rekordi_<age group><m|w>[d].html). Used only by
# tools/check_records.py and tools/gen_record_events.py; the database is
# built from the season tables alone.
RECORDS_FILENAME_RE = re.compile(r'^rekordi_(ss|ms|jj|mj|dd|md)(m|w)(d)?\.html$')
# Everything after this heading is "Najbolji rezultati / Best Performances":
# real results, but in events that aren't record events for the category.
BEST_PERFORMANCES_MARK = 'Najbolji rezultati'


@dataclass
class RecordRow:
    age_group_code: str
    gender: str                 # 'M' / 'F'
    indoor: bool
    event: str                  # has.hr's event name, e.g. "Kugla (5 kg)"
    mark_raw: str               # cleaned: no "=", "*" or spaces
    wind: str | None
    name: str | None            # individual results
    birth_year: int | None
    club_code: str | None
    team: str | None            # relays: "AK AGRAM, Zagreb"
    legs: list                  # relays: runner names (no birth years)
    venue: str
    perf_date: str              # ISO
    best_performance: bool      # from the "Najbolji rezultati" part


def _record_cell_text(raw):
    raw = re.sub(r'(?is)<span class="tooltiptext">.*?</span>', '', raw)
    raw = re.sub(r'(?i)<br\s*/?>', ' ', raw)
    return ' '.join(html.unescape(TAG_RE.sub(' ', raw)).split())


def parse_records_page(path):
    """One record list page -> [RecordRow]. Equalled records (empty event
    cell) repeat the previous event; relay runners come from the
    "stafetaSastav" row under the relay."""
    path = Path(path)
    m = RECORDS_FILENAME_RE.match(path.name)
    if not m:
        raise ValueError(f"Unrecognized records filename: {path.name}")
    age_group_code, gender, indoor = m[1], 'F' if m[2] == 'w' else 'M', bool(m[3])
    text = path.read_bytes().decode('cp1250', errors='replace')
    split = text.find(BEST_PERFORMANCES_MARK)
    rows = []
    event = None
    for row_match in re.finditer(r'(?is)<tr[^>]*>(.*?)</tr>', text):
        cells = {}
        for cls, body in re.findall(r'(?is)<td class="([a-zA-Z]+?)0?(?: \w+)?"[^>]*>(.*?)</td>', row_match[1]):
            cells.setdefault(cls, _record_cell_text(body))
        if 'stafetaSastav' in cells and rows and rows[-1].team is not None:
            rows[-1].legs = [n.strip() for n in cells['stafetaSastav'].split(',') if n.strip()]
            continue
        mark = cells.get('rezultat', '')
        if 'disciplina' not in cells or not mark or mark.startswith('Rezultat'):
            continue
        # An empty event cell: another holder of the same (equalled) record.
        event = cells['disciplina'] or event
        date_match = re.search(r'(\d{1,2})\.(\d{1,2})\.(\d{4})\s*$', cells.get('datum', ''))
        if event is None or not date_match:
            continue
        birth = cells.get('godina', '')
        is_relay = not re.fullmatch(r'\d{4}', birth or '') and 'klub' not in cells
        wind = re.sub(r'[()\s]', '', cells.get('vjetar', '')) or None
        rows.append(RecordRow(
            age_group_code=age_group_code,
            gender=gender,
            indoor=indoor,
            event=event,
            mark_raw=re.sub(r'[=*\s]', '', mark),
            wind=wind,
            name=None if is_relay else cells.get('natjecatelj'),
            birth_year=int(birth) if re.fullmatch(r'\d{4}', birth or '') else None,
            club_code=cells.get('klub') or None,
            team=cells.get('natjecatelj') if is_relay else None,
            legs=[],
            venue=re.sub(r'\s*\([A-Z]{3}\)\s*$', '', cells.get('mjesto', '')),
            perf_date=f'{date_match[3]}-{int(date_match[2]):02d}-{int(date_match[1]):02d}',
            best_performance=split != -1 and row_match.start() > split,
        ))
    return rows


def parse_clubs_page(path):
    """One page of has.hr's club directory -> [(code, name, city)]. Each club
    is a card: <h2 class="uk-h3"> with the name, then <p class="uk-text-muted">
    with the city, then a plain <div> with the code."""
    raw = Path(path).read_text(encoding='utf-8', errors='replace')
    soup = BeautifulSoup(raw, 'html.parser')

    clubs = []
    for h2 in soup.find_all('h2', class_='uk-h3'):
        name_tag = h2.find('a')
        name = name_tag.get_text(strip=True) if name_tag else h2.get_text(strip=True)

        city_p = h2.find_next_sibling('p', class_='uk-text-muted')
        city = city_p.get_text(strip=True) if city_p else None

        code_div = city_p.find_next_sibling('div') if city_p else None
        code = code_div.get_text(strip=True) if code_div else None

        if code:
            clubs.append((code, name, city or None))
    return clubs
