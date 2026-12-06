"""Generates app/record_events.py from has.hr's national record lists, as
downloaded by downloader.download_records into data/tablice_sezone/rekordi/.

Run after has.hr adds an event to a list (new events then need a line in
the hand-made tables below if their name alone doesn't say which of our
disciplines they are):
    py -m tools.gen_record_events
"""
import pprint
import re
from pathlib import Path

from pipeline.parse_tables import RECORDS_FILENAME_RE, normalize_discipline_name, parse_records_page

RECORDS_DIR = Path(__file__).resolve().parent.parent / 'data' / 'tablice_sezone' / 'rekordi'
OUT = Path(__file__).resolve().parent.parent / 'app' / 'record_events.py'

CATS = {'ss': 'senior', 'ms': 'u23', 'jj': 'u20', 'mj': 'u18', 'dd': 'u16', 'md': 'u14'}
SENIOR = {0: {'Kugla': '7,26 kg', 'Disk': '2 kg', 'Koplje': '800 g', 'Kladivo': '7,26 kg'},
          1: {'Kugla': '4 kg', 'Disk': '1 kg', 'Koplje': '600 g', 'Kladivo': '4 kg'}}

# Events whose name alone doesn't say which of ours they are: hurdle heights
# and steeple barriers depend on sex and age group, multi-events on has.hr's
# numbered versions (footnotes of each table). Keyed (table, has.hr name).
M_OUT = {
    '110 m prepone': ['110 m prepone', '110 m prepone (h=1,067m)'],
    '110 m prepone (0,990m)': ['110 m prepone (h=0,991m)'],
    '110 m prepone (0,914 m)': ['110 m prepone (h=0,914m)'],
    '100 m prepone (0,840m)': ['100 m prepone (h=0,840m)'],
    '80 m prepone (0,762m/7,5m)': ['80 m prepone (h=0,762m/d=7,5m)'],
    '200 m prepone (0,762m/35m)': ['200 m prepone (0,762m/35m/5pr)'],
    '400 m prepone': ['400 m prepone'],
    '300 m prepone': ['300 m prepone'],
    '400 m prepone (0,840 m)': ['400 m prepone (h=0,840m)'],
    '400 m prepone (0,840m)': ['400 m prepone (h=0,840m)'],
    '300 m prepone (0,840 m)': ['300 m prepone (h=0,840m)'],
    '300 m prepone (0,840m)': ['300 m prepone (h=0,840m)'],
    '300 m prepone (0,762m-7pr)': ['300 m prepone (h=0,762m)'],
    '3000 m zapreke': ['3000 m zapreke', '3000 m zapr.'],
    '2000 m zapreke': ['2000 m zapreke'],
    '2000 m zapreke (0,84m)': ['2000 m zapreke (h=0,840m)'],
    # Pre-2002 U18/U20 event over 0,914 m barriers; ours is U16's 0,762 m.
    '1500 m zapreke': ['1500 m zapreke (h=0,914m)'],
    '1500 m zapreke (0,762 m)': ['1500 m zapreke'],
}
W_OUT = {
    '100 m prepone': ['100 m prepone'],
    '100 m prepone (0,762m)': ['100 m prepone (h=0,762m/d=8,5m)', '100 m prepone (h=0,762m)', '100 m prepone(h=76,2)'],
    '100 m prepone (0,762m/8,25m)': ['100 m prepone (h=0,762m/d=8,25m)'],
    # 2002-2008 times without hurdle spacing count for U18 (8,5 m) only.
    '100 m prepone (0,762m/8m)': ['100 m prepone (h=0,762m/d=8m)'],
    '80 m prepone (0,762m/7,5m)': ['80 m prepone (h=0,762m/d=7,5m)'],
    '200 m prepone (0,762m/35m)': ['200 m prepone (0,762m/35m/5pr)'],
    '300 m prepone': ['300 m prepone', '300 m prepone (h=0,762m)', '300 m prepone (0,76m)'],
    '300 m prepone (0,762m-7pr)': ['300 m prepone (h=0,762m)', '300 m prepone (0,76m)', '300 m prepone'],
    '400 m prepone': ['400 m prepone'],
    '3000 m zapreke': ['3000 m zapreke', '3000 m zapr.'],
    '2000 m zapreke': ['2000 m zapreke'],
    '1500 m zapreke (0,762 m)': ['1500 m zapreke'],
}
M_IN = {
    '60 m prepone': ['60 m prepone'],
    '60 m prepone (0,991m)': ['60 m prepone (h=0,991m)', '60 m prepone (h=99,1)'],
    '60 m prepone (0,914m)': ['60 m prepone (h=0,914m)'],
    '60 m prepone (0,84m)': ['60 m prepone (h=0,840m)'],
    '50 m prepone': ['50 m prepone'], '55 m prepone': ['55 m prepone'],
    '55 m prepone (0,762m/7,5m)': ['55 m prepone (h=0,762m/d=7,5m)'],
}
W_IN = {
    '60 m prepone': ['60 m prepone'],
    '60 m prepone (0,762m/8,5m)': ['60 m prepone (h=0,762m/d=8,5m)'],
    '60 m prepone (0,762m)': ['60 m prepone (h=0,762m/d=8m)', '60 m prepone (h=0,762m/d=8,25m)'],
    '50 m prepone': ['50 m prepone'], '55 m prepone': ['55 m prepone'],
    '55 m prepone (0,762m/7,5m)': ['55 m prepone (h=0,762m/d=7,5m)'],
}
SURFACE = {(0, 0): M_OUT, (1, 0): W_OUT, (0, 1): M_IN, (1, 1): W_IN}
COMBINED = {
    ('jj', 0, 0, 'Desetoboj (1)'): ['Desetoboj (kugla 6kg, 110m pr. 0,99m, disk 1,75kg)'],
    ('mj', 0, 0, 'Desetoboj (1)'): ['Desetoboj (kugla 5kg, 110m pr. 0,914m, disk 1,5kg, koplje 700g, 1500m)'],
    ('mj', 0, 0, 'Desetoboj (4)'): ['Desetoboj (kugla 5kg, 110m pr. 0,914m, disk 1,5kg, koplje 700g, 1000m)'],
    ('mj', 0, 0, 'Osmoboj (2)'): ['Osmoboj (100m, dalj, kugla 5kg, 400m, 110m pr. 0,914m, vis, koplje 700g, 1000m)'],
    ('mj', 0, 0, 'Sedmoboj (3)'): ['Sedmoboj (100m, dalj, kugla 5kg, vis, 110m pr. 0,914m, koplje 600g, 1000m)'],
    ('dd', 0, 0, 'Šestoboj (1)'): ['Šestoboj (60m, dalj, kugla 4kg, 100m pr. 0,84m, vis, 800m)'],
    ('dd', 0, 0, 'Osmoboj (2)'): ['Osmoboj (100m, dalj, kugla 4kg, 300m, 100m pr. 0,84m, vis, koplje 600g, 1000m)'],
    ('md', 0, 0, 'Šestoboj (1)'): ['Šestoboj (60m, dalj-zona, kugla 3kg, 80m pr. 0,762m, vis, 600m)'],
    # has.hr's (2) ends in 600 m; 2022-2024 tables printed it with 400 m.
    ('md', 0, 0, 'Četveroboj (2)'): ['Četveroboj (80m pr. 0,762m, kugla 3kg, vis, 600m)',
                                     'Četveroboj (80m pr. 0,762m, kugla 3kg, vis, 400m)'],
    ('jj', 0, 1, 'Sedmoboj (1)'): ['Sedmoboj (60m, dalj, kugla 6kg, vis, 60m pr. 0,99m, motka, 1000m)'],
    ('mj', 0, 1, 'Sedmoboj (1)'): ['Sedmoboj (60m, dalj, kugla 5kg, vis, 60m pr. 0,914m, motka, 1000m)'],
    ('dd', 0, 1, 'Šestoboj (1)'): ['Šestoboj (60m, dalj, kugla 4kg, 60m pr. 0,84m, vis, 800m)'],
    ('dd', 0, 1, 'Petoboj (2)'): ['Petoboj (60m pr. 0,84m, dalj, kugla 4kg, vis, 800m)'],
    ('md', 0, 1, 'Četveroboj (1)'): ['Četveroboj (55m pr. 0,762m, vis, kugla 3kg, dalj-zona)'],
    ('md', 0, 1, 'Četveroboj (2)'): ['Četveroboj (55m pr. 0,762m, kugla 3kg, dalj-zona, 400m)'],
    ('mj', 1, 0, 'Sedmoboj (1)'): ['Sedmoboj (100m pr. 0,762m, vis, kugla 4kg, 200m, dalj, koplje 600g, 800m)'],
    ('mj', 1, 0, 'Sedmoboj (2)'): ['Sedmoboj (100m pr. 0,762m, vis, kugla 3kg, 200m, dalj, koplje 500g, 800m)'],
    ('mj', 1, 0, 'Petoboj (3)'): ['Petoboj (100m pr. 0,762m, vis, 100m, kugla 3kg, 800m)'],
    ('dd', 1, 0, 'Šestoboj (1)'): ['Šestoboj (60m, dalj, kugla 3kg, 100m pr. 0,762m, vis, 600m)'],
    ('dd', 1, 0, 'Šestoboj (2)'): ['Šestoboj (100m pr. 0,762m, vis, kugla 3kg, dalj, koplje 500g, 600m)'],
    ('dd', 1, 0, 'Petoboj (3)'): ['Petoboj (100m pr. 0,762m, vis, 100m, kugla 3kg, 800m)'],
    ('md', 1, 0, 'Četveroboj (1)'): ['Četveroboj (80m pr. 0,762m, vis, kugla 2kg, 400m)'],
    ('mj', 1, 1, 'Petoboj (1)'): ['Petoboj (60m pr. 0,762m, vis, kugla 3kg, dalj, 800m)'],
    ('dd', 1, 1, 'Petoboj (1)'): ['Petoboj (60m pr. 0,762m, vis, kugla 3kg, dalj, 600m)'],
    ('md', 1, 1, 'Četveroboj (1)'): ['Četveroboj (55m pr. 0,762m, dalj-zona, kugla 3kg, vis)'],
    ('md', 1, 1, 'Četveroboj (2)'): ['Četveroboj (55m pr. 0,762m, dalj-zona, kugla 2kg, 400m)'],
}

def candidates(h, female):
    h = h.replace('3.000', '3000')
    c = []
    m = re.fullmatch(r'(\d+) m', h)
    if m: c = [f'{m[1]}m']
    if h == '400 m (visoki start)': c = [h]
    m = re.fullmatch(r'(\d+) km', h)
    if m: c = [f'{m[1]} km (cesta)', h]
    m = re.fullmatch(r'(\d+) (k?m) hodanje', h)
    if m: c = [h, f'{m[1]} hodanje', f'{h} (cesta)']
    m = re.fullmatch(r'(\d+(?: x \d+)+|[\d-]+) m(?: \((klupski|mješovita)\))?', h)
    if m: c = [m[1].replace(' ', '') + 'm' + (' (mix)' if m[2] == 'mješovita' else '')]
    if h == 'Preponaška štafeta (mješovita)': c = ['Preponaška štafeta (mix)']
    if h == '4 x 400 m (mješovita-klupski)': c = ['4x400m (mix)']
    if h == 'Maraton hodanje': c = ['Maraton hodanje (cesta)']
    if h == 'Maratonska štafeta u brzom hodanju (mješovita)': c = ['Maratonska štafeta u brzom hodanje (mix)']
    if h in ('Milja', 'Polumaraton', 'Maraton', 'Dalj', 'Vis', 'Troskok', 'Motka', 'Dalj (zona)') \
            or re.fullmatch(r'\d+ sat[ia]?', h) or re.fullmatch(r'(Desetoboj|Sedmoboj|Petoboj)', h):
        c = [h]
    m = re.fullmatch(r'(Kugla|Disk|Koplje|Kladivo|Vortex)(?: \(([\d,]+) ?(kg|g)\))?', h)
    if m:
        if m[2]:
            c = [f'{m[1]} ({m[2]} {m[3]})'] + (['Vortex'] if m[1] == 'Vortex' else [])
        else:
            c = [m[1], f'{m[1]} ({SENIOR[female][m[1]]})']
    return c or [normalize_discipline_name(h)]


def has_event_names(code, female, indoor, event):
    """Our discipline names for one has.hr event; the first is where an
    imported record result is stored."""
    return (COMBINED.get((code, female, indoor, event))
            or SURFACE[(female, indoor)].get(event)
            or candidates(event, female))


def record_label(code, female, indoor, event, names):
    label = re.sub(r' \((klupski|mješovita-klupski)\)$',
                   lambda m: '' if m[1] == 'klupski' else ' (mješovita)', event).replace('3.000', '3000')
    # has.hr's "Sedmoboj (2)" only means something next to its footnote;
    # ours spells out the version.
    return names[0] if re.search(r'\(\d\)$', label) else label


def main():
    has_events, record_events = {}, {}
    for path in sorted(RECORDS_DIR.glob('rekordi_*.html')):
        m = RECORDS_FILENAME_RE.match(path.name)
        code, female, indoor = m[1], int(m[2] == 'w'), int(bool(m[3]))
        entries, used = [], set()
        for row in parse_records_page(path):
            names = has_event_names(code, female, indoor, row.event)
            has_events[(code, bool(female), bool(indoor), row.event)] = names
            if row.best_performance or frozenset(names) in used:
                continue  # "4 x 400 m (klupski)" after "4 x 400 m"
            used.add(frozenset(names))
            entries.append((record_label(code, female, indoor, row.event, names), names))
        record_events[(CATS[code], bool(female), bool(indoor))] = entries
    with open(OUT, 'w', encoding='utf-8') as f:
        f.write('''"""Generated by tools/gen_record_events.py from has.hr's national record lists
(https://www.has.hr/images/stories/HAS/rekordi/rekordi.html) -- don't edit by hand.

RECORD_EVENTS: (category, female, indoor) -> [(has.hr event name, [our
discipline names it covers])] in has.hr's order: the events a category keeps
records in (not its "Najbolji rezultati" part), so no "Kugla (6 kg)" in
senior records, and differently written names of one event ("Kugla" and
"Kugla (7,26 kg)") count as one record. Mixed relays are stored under the
men's disciplines.

HAS_EVENTS: (age group code, female, indoor, has.hr event name) -> our
discipline names it covers; used by tools/check_records.py.
"""

''')
        f.write('RECORD_EVENTS = ' + pprint.pformat(record_events, width=100, sort_dicts=False) + '\n\n')
        f.write('HAS_EVENTS = ' + pprint.pformat(has_events, width=100, sort_dicts=False) + '\n')


if __name__ == '__main__':
    main()
