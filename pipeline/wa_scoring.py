"""World Athletics points: the WA Scoring Tables (2025 edition) and the
mapping from has.hr events to their columns. Used by build_db.py, which
stores race.wa_points for every result it loads.

  Scorer().score(gender, column, mark_value) -> points or None
  resolve_column(has.hr event, gender, age group, indoor) -> WA column or None

The tables come from data/wa_scoring_cache.json (tracked in git). Only when
it's missing (or load_tables(rebuild=True)) is the PDF itself parsed, which
needs pypdf and the PDF in data/ (not in git).

The PDF is a lookup table, not a formula: each page has a header ("Points
<col> <col> ..." or mirrored "<col> ... Points") and then rows of points and
one mark per column. SECTIONS lists the sections and their columns, read by
hand from the book.
"""

import json
import re
from bisect import bisect_left
from pathlib import Path

# pypdf is imported inside build_tables(): only rebuilding the cache needs it.

PDF_PATH = Path(__file__).resolve().parent.parent / "data" / "World Athletics Scoring Tables of Athletics (3).pdf"
CACHE_PATH = Path(__file__).resolve().parent.parent / "data" / "wa_scoring_cache.json"

# Column headings exactly as printed in the PDF. "sh" = short track (indoor).
SPRINTS_I_COLS = ['50m', '55m', '60m', '100m', '200m', '200m sh']
SPRINTS_II_COLS = ['300m', '300m sh', '400m', '400m sh', '500m', '500m sh']
MD_I_COLS = ['600m', '600m sh', '800m', '800m sh', '1000m', '1000m sh']
MD_II_COLS = ['1500m', '1500m sh', 'Mile', 'Mile sh', '2000m', '2000m sh', '2000m SC', '3000m SC']
LONG_DIST_COLS = ['3000m', '3000m sh', '2 Miles', '2 Miles sh', '5000m', '5000m sh', '10000m']
ROAD_I_COLS = ['Mile', '5 km', '10 km', '15 km', '10 Miles', '20 km']
ROAD_II_COLS = ['HM', '25 km', '30 km', 'Marathon', '100 km']
RW_ROAD_I_COLS = ['3km W', '5km W', '10km W', '15km W', '20km W']
RW_ROAD_II_COLS = ['HMW', '30km W', '35km W', 'MarW', '50km W']
RW_TRACK_I_COLS = ['3000mW', '5000mW', '10,000mW', '15,000mW']
RW_TRACK_II_COLS = ['20,000mW', '30,000mW', '35,000mW', '50,000mW']
# Includes the mixed 4x400m pair, used for mixed relays (MIXED_RELAY_COLUMN_MAP).
RELAYS_COLS = ['4x100m', '4x200m', '4x200m sh', '4x400m', '4x400m sh', '4x400mix', '4x400mix sh']

# (section, gender, printed page of the section's title page, columns), in
# book order. The END sentinel marks where the last section stops.
SECTIONS = [
    ('SPRINTS_I', 'M', 8, SPRINTS_I_COLS),
    ('SPRINTS_II', 'M', 38, SPRINTS_II_COLS),
    ('HURDLES', 'M', 68, ['50mH', '55mH', '60mH', '110mH', '300mH', '400mH']),
    ('RELAYS', 'M', 98, RELAYS_COLS),
    ('MD_I', 'M', 128, MD_I_COLS),
    ('MD_II', 'M', 158, MD_II_COLS),
    ('LONG_DIST', 'M', 188, LONG_DIST_COLS),
    ('ROAD_I', 'M', 218, ROAD_I_COLS),
    ('ROAD_II', 'M', 248, ROAD_II_COLS),
    ('RW_ROAD_I', 'M', 278, RW_ROAD_I_COLS),
    ('RW_ROAD_II', 'M', 308, RW_ROAD_II_COLS),
    ('RW_TRACK_I', 'M', 337, RW_TRACK_I_COLS),
    ('RW_TRACK_II', 'M', 367, RW_TRACK_II_COLS),
    ('JUMPS', 'M', 397, ['HJ', 'PV', 'LJ', 'TJ', 'SP', 'DT', 'HT', 'JT', 'Hept. sh', 'Dec.']),
    ('SPRINTS_I', 'F', 427, SPRINTS_I_COLS),
    ('SPRINTS_II', 'F', 457, SPRINTS_II_COLS),
    ('HURDLES', 'F', 487, ['50mH', '55mH', '60mH', '100mH', '300mH', '400mH']),
    ('RELAYS', 'F', 517, RELAYS_COLS),
    ('MD_I', 'F', 547, MD_I_COLS),
    ('MD_II', 'F', 577, MD_II_COLS),
    ('LONG_DIST', 'F', 607, LONG_DIST_COLS),
    ('ROAD_I', 'F', 637, ROAD_I_COLS),
    ('ROAD_II', 'F', 667, ROAD_II_COLS),
    ('RW_ROAD_I', 'F', 697, RW_ROAD_I_COLS),
    ('RW_ROAD_II', 'F', 727, ['HMW', '30km W', '35 km W', 'MarW', '50km W']),
    ('RW_TRACK_I', 'F', 757, RW_TRACK_I_COLS),
    ('RW_TRACK_II', 'F', 787, RW_TRACK_II_COLS),
    ('JUMPS', 'F', 817, ['HJ', 'PV', 'LJ', 'TJ', 'SP', 'DT', 'HT', 'JT', 'Pent. sh', 'Hept.']),
    ('END', None, 846, None),  # sentinel marking where the last real section ends
]

# Bigger mark = better (jumps, throws, combined events); everything else is a time.
HIGHER_IS_BETTER_COLUMNS = {'HJ', 'PV', 'LJ', 'TJ', 'SP', 'DT', 'HT', 'JT', 'Hept.sh', 'Dec.',
                            'Pent.sh', 'Hept.'}


def norm_col(name):
    """Column names sometimes differ in spacing between the men's/women's pages of the same
    table (e.g. men's '35km W' vs women's '35 km W') -- normalize by dropping spaces so both
    sides key to the same column."""
    return name.replace(' ', '')


def _mark_to_float(mark):
    """A mark as printed in the PDF ('10.23', '1:02:15', '-') -> seconds or
    metres, or None."""
    mark = mark.strip()
    if not mark or mark == '-':
        return None
    mark = mark.replace(',', '')  # thousands separators in column headers don't appear in data
    if ':' in mark:
        # "H:MM:SS.ss" or "MM:SS.ss" -> seconds.
        parts = mark.split(':')
        try:
            total = float(parts[-1])
            for i, part in enumerate(reversed(parts[:-1])):
                total += int(part) * (60 ** (i + 1))
            return total
        except ValueError:
            return None
    try:
        return float(mark)
    except ValueError:
        return None


def _parse_section_pages(reader, gender, start_idx, end_idx, columns):
    """Returns {column_name: {mark_float: points}} for one section's data pages."""
    # Header in either layout; \s+ because extracted text spacing varies.
    header_re_first = re.compile(
        r'Points\s+' + r'\s+'.join(re.escape(c) for c in columns)
    )
    header_re_last = re.compile(
        r'\s+'.join(re.escape(c) for c in columns) + r'\s+Points'
    )
    tables = {norm_col(c): {} for c in columns}
    ncols = len(columns)

    for idx in range(start_idx, end_idx + 1):
        text = reader.pages[idx].extract_text() or ''
        m = header_re_first.search(text)
        points_first = True
        if not m:
            m = header_re_last.search(text)
            points_first = False
        if not m:
            # No table on this page.
            continue
        remainder = text[m.end():]
        # The data after the header, as a flat token list; rows are rebuilt by
        # counting (points + one mark per column), dropping a partial last row.
        tokens = re.findall(r'\S+', remainder)
        nrows = len(tokens) // (ncols + 1)
        for r in range(nrows):
            chunk = tokens[r * (ncols + 1):(r + 1) * (ncols + 1)]
            if points_first:
                points_tok, marks = chunk[0], chunk[1:]
            else:
                points_tok, marks = chunk[-1], chunk[:-1]
            try:
                points = int(points_tok)
            except ValueError:
                # Messy extraction: not a row.
                continue
            for col, mark in zip(columns, marks):
                val = _mark_to_float(mark)
                col_key = norm_col(col)
                # Rows run from most to fewest points; keep a mark's first one.
                if val is not None and val not in tables[col_key]:
                    tables[col_key][val] = points
    return tables


def build_tables():
    """Parses the whole PDF (slow; load_tables caches the result).
    Returns {'M': {column: {mark: points}}, 'F': {...}}."""
    from pypdf import PdfReader
    reader = PdfReader(str(PDF_PATH))
    tables = {'M': {}, 'F': {}}
    for i, (name, gender, printed_start, columns) in enumerate(SECTIONS):
        if columns is None:
            continue  # the END sentinel -- not a real section, nothing to parse
        # Printed page numbers are 1-based, reader.pages 0-based. A section's
        # data runs from after its title page to before the next section's.
        title_idx = printed_start - 1
        next_printed_start = SECTIONS[i + 1][2]
        next_title_idx = next_printed_start - 1
        data_start = title_idx + 1
        data_end = next_title_idx - 1
        section_tables = _parse_section_pages(reader, gender, data_start, data_end, columns)
        tables[gender].update(section_tables)
        print(f"{name} ({gender}): parsed {sum(len(v) for v in section_tables.values())} entries "
              f"across {len(columns)} columns [pages {data_start}-{data_end}]")
    return tables


def load_tables(rebuild=False):
    """The mark->points tables, from the JSON cache unless rebuild=True or
    there's no cache yet (then parsed from the PDF and cached)."""
    if CACHE_PATH.exists() and not rebuild:
        with open(CACHE_PATH, encoding='utf-8') as f:
            raw = json.load(f)
        # JSON keys are strings; turn the marks back into floats.
        return {
            gender: {col: {float(k): v for k, v in marks.items()} for col, marks in cols.items()}
            for gender, cols in raw.items()
        }
    tables = build_tables()
    with open(CACHE_PATH, 'w', encoding='utf-8') as f:
        json.dump(tables, f)
    return tables


class Scorer:
    """Answers "how many WA points is this mark worth?"."""

    def __init__(self, rebuild=False):
        self.tables = load_tables(rebuild=rebuild)
        # Sorted mark lists per (gender, column), built on first use.
        self._sorted_keys = {}

    def _sorted(self, gender, column):
        """Sorted marks of one table, for the in-between lookup in score()."""
        key = (gender, column)
        if key not in self._sorted_keys:
            self._sorted_keys[key] = sorted(self.tables[gender][column].keys())
        return self._sorted_keys[key]

    def score(self, gender, column, mark_value):
        """Points for mark_value, or None if the event/mark can't be scored."""
        column = norm_col(column)
        table = self.tables.get(gender, {}).get(column)
        if not table or mark_value is None:
            return None
        if mark_value in table:
            return table[mark_value]
        keys = self._sorted(gender, column)
        if not keys:
            return None
        # A mark between two table rows gets the lower score (WA's rule): for
        # times the next slower mark, for distances the next shorter one.
        # Checked against a club's published 2025 ranking: 93/100 in-between
        # marks match this, against 66/100 for rounding to the nearest mark.
        higher_better = column in HIGHER_IS_BETTER_COLUMNS
        pos = bisect_left(keys, mark_value)
        if higher_better:
            if pos == 0:
                return None
            return table[keys[pos - 1]]
        if pos >= len(keys):
            return None
        return table[keys[pos]]


# --- has.hr event -> WA column --------------------------------------------------
# build_db.py calls resolve_column() for every result (all years, all clubs).

# has.hr's raw (bilingual) event name -> (WA column, has a separate indoor
# "sh" column). Youth variants (other hurdle heights, implement weights) aren't
# here: WA has no table for them, so they get no points.
EVENT_MAP = {
    '10 km (cesta) / 10 km (Road Race)': ('10 km', False),
    '100 m': ('100m', False),
    '100 m prepone / 100 m Hurdles': ('100mH', False),
    '1000 m': ('1000m', True),
    '10000 m': ('10000m', False),
    '110 m prepone / 110 m Hurdles': ('110mH', False),
    '1500 m': ('1500m', True),
    '2 milje / 2 Milles': ('2 Miles', True),
    '200 m': ('200m', True),
    '2000 m': ('2000m', True),
    '2000 m zapreke / 2000 m Steeplechase': ('2000m SC', False),
    '3000 m': ('3000m', True),
    '3000 m zapreke / 3000 m Steeplechase': ('3000m SC', False),
    '300 m': ('300m', True),
    '400 m': ('400m', True),
    '400 m prepone / 400 m Hurdles': ('400mH', False),
    '5 km (cesta)': ('5 km', False),
    '5 km (cesta) / 5 km (Road Race)': ('5 km', False),
    '50 m': ('50m', False),
    '500 m': ('500m', True),
    '5000 m': ('5000m', True),
    '55 m': ('55m', False),
    '55 m prepone / 55 m Hurdles': ('55mH', False),
    '60 m': ('60m', False),
    '60 m prepone / 60 m Hurdles': ('60mH', False),
    '600 m': ('600m', True),
    '800 m': ('800m', True),
    'Dalj / Long Jump': ('LJ', False),
    'Disk / Discus Throw': ('DT', False),
    'Kladivo / Hammer Throw': ('HT', False),
    'Koplje / Javelin Throw': ('JT', False),
    'Kugla / Shot Put': ('SP', False),
    'Milja / One Mille': ('Mile', True),
    'Motka / Pole Vault': ('PV', False),
    'Polumaraton / Half Marathon': ('HM', False),
    'Maraton / Marathon': ('Marathon', False),
    'Troskok / Triple Jump': ('TJ', False),
    'Vis / High Jump': ('HJ', False),
    '35 km hodanje (cesta) / 35 km Road Race Walking': ('35km W', False),
    '20 km hodanje (cesta) / 20 km Road Race Walking': ('20km W', False),
    '10 km hodanje (cesta) / 10 km Road Race Walking': ('10km W', False),
    '10000 hodanje / 10000 m Race Walking': ('10,000mW', False),
    '5000 m hodanje / 5000 Race Walking': ('5000mW', False),
    '3000 m hodanje / 3000 m Race Walking': ('3000mW', False),
    '5 km hodanje (cesta) / 5 km Road Race Walking': ('5km W', False),
    '3 km hodanje (cesta) / 3 km Road Race Walking': ('3km W', False),
    '50 m prepone / 50 m Hurdles': ('50mH', False),
}

# The relays WA has tables for: (column, has an indoor "sh" column). Relay
# names drift in spacing ("4x100m", "4 x 100", "4 x 100 m"), so
# _relay_column normalizes them before looking them up here.
RELAY_COLUMN_MAP = {
    '4x100m': ('4x100m', False),
    '4x200m': ('4x200m', True),
    '4x400m': ('4x400m', True),
}

# WA's only mixed relay table is 4x400m. A mixed 4x100/4x200 gets no points
# rather than falling back to a men's or women's column.
MIXED_RELAY_COLUMN_MAP = {
    '4x400m': ('4x400mix', True),
}


def _relay_column(discipline_name, indoor, gender):
    """WA column for a relay, or None (medleys, 4x60m, 4x300m, 4x800m...).
    Mixed relays (gender 'X') use MIXED_RELAY_COLUMN_MAP."""
    collapsed = re.sub(r'\s*x\s*', 'x', discipline_name.strip(), flags=re.IGNORECASE)
    collapsed = re.sub(r'(\d)\s+m\b', r'\1m', collapsed)
    # has.hr sometimes leaves out the unit ("4 x 400"); add it back, as
    # parse_tables.normalize_discipline_name does.
    if re.search(r'\d$', collapsed):
        collapsed += 'm'
    column_map = MIXED_RELAY_COLUMN_MAP if gender == 'X' else RELAY_COLUMN_MAP
    mapping = column_map.get(collapsed)
    if mapping is None:
        return None
    column, has_indoor_variant = mapping
    return column + ' sh' if indoor and has_indoor_variant else column


def resolve_column(discipline_name, gender, age_group_code, indoor):
    """WA scoring column for one has.hr result, or None when WA has no table
    for the event (e.g. youth hurdle heights and implement weights)."""
    if re.match(r'^\d+\s*x\s*\d+', discipline_name, re.IGNORECASE):
        return _relay_column(discipline_name, indoor, gender)
    # WA's pentathlon table only applies to senior/U23 women.
    if discipline_name == 'Petoboj / Pentathlon':
        if gender == 'F' and age_group_code in ('ss', 'ms'):
            return 'Pent.sh'
        return None
    mapping = EVENT_MAP.get(discipline_name)
    if mapping is None:
        return None
    column, has_indoor_variant = mapping
    if indoor and has_indoor_variant:
        return column + ' sh'
    return column
