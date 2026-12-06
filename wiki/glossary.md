# Glossary

## has.hr age-group codes

Used in file names (`ssm26.html`), `race.age_groups` and `parse_tables`.

| Code | Croatian | Category | Age in season |
|---|---|---|---|
| `ss` | Seniori | senior | any |
| `ms` | Mlađi seniori | U23 | 20–22 |
| `jj` | Juniori | U20 | ≤ 19 |
| `mj` | Mlađi juniori | U18 | ≤ 17 |
| `dd` | Kadeti | U16 | ≤ 15 |
| `md` | Mlađi kadeti | U14 | ≤ 13 |

File name = code + `m`/`w` (men/women) + 2-digit year + optional `d` (indoor):
`mjw25d.html` = U18 women, 2025, indoor.

## Croatian terms in the data and code

| Term | Meaning |
|---|---|
| tablice sezone | season tables (has.hr's yearly result lists) |
| dvorana | indoor (hall) |
| cesta | road (race) |
| rekordi | records |
| Najbolji rezultati | best performances (has.hr's non-record part of a record list) |
| klubovi | clubs |
| štafeta | relay |
| ne klubska | "not a club one": suffix for national-team relay disciplines |
| reprezentacija | national team |
| ručno (mjerenje) | hand (timing) |
| vjetar / vjetra | wind / wind-assisted |
| neregularni uvjeti | irregular conditions |
| izvan stadiona | out of stadium |
| prepone | hurdles |
| zapreke | steeplechase |
| hodanje | race walk |
| dalj, vis, troskok, motka | long jump, high jump, triple jump, pole vault |
| kugla, disk, koplje, kladivo | shot put, discus, javelin, hammer |
| loptica, vortex | ball throw, vortex (youth throws) |
| troboj … desetoboj | 3- … 10-event combined events (sedmoboj = heptathlon) |
| sat / sati / sata | hour(s): fixed-time runs where the mark is a distance |
| polumaraton, maraton | half marathon, marathon |
| milja | mile |

## Project terms

| Term | Meaning |
|---|---|
| race | one physical result (one row even if has.hr lists it in several tables) |
| raceathlete | an athlete's link to a race (one per runner for relays) |
| SB / PB | season best / personal best |
| standard discipline | an event WA has a points table for (`discipline.standard = 1`) |
| bracket | rank category (senior, u23, u20, u18, u16, u14) |
| IND | unattached: athlete without a (current) has.hr club |
| scope | national vs international ranking run |
