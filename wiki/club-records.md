# Club records

Club records follow has.hr's national record lists:

- the same events,
- in the same order,
- with the same names,
- under the same rules,

but limited to athletes on the club's roster. Code: `_compute_records` in
`app/api.py`.

## Which events

Each category and sex has exactly the events of has.hr's record list for it
(not its "Najbolji rezultati / Best performances" part). So senior records
have no 6 kg shot put. The lists are in `app/record_events.py`, which is
generated:

```
RECORD_EVENTS[(category, female, indoor)] = [(has.hr event name, [our discipline names]), ...]
```

One has.hr event can cover several of our disciplines ("Kugla" and
"Kugla (7,26 kg)" are the same record). The mapping comes from
`tools/gen_record_events.py`. Its hand-made tables cover the cases where the
name alone doesn't say which discipline it is: hurdle heights,
steeplechase barriers and has.hr's numbered combined-event versions. Rerun
it when has.hr adds an event.

## Categories

| Category | Age (season year − birth year) | Relays also count if listed in |
|---|---|---|
| senior | any | any table |
| u23 | 20–22 | `ms` |
| u20 | ≤ 19 | `jj`, `mj`, `dd`, `md` |
| u18 | ≤ 17 | `mj`, `dd`, `md` |
| u16 | ≤ 15 | `dd`, `md` |
| u14 | ≤ 13 | `md` |

U20 and younger nest (a U16 mark also counts for U18 and U20). U23 doesn't:
it's ages 20–22 only, matching every U23 holder on has.hr.

## A mark counts when

- **Roster:** the athlete was on the club's roster that season (`clubathlete`).
- **Legal:** it isn't `exclude_from_ranking` (wind-assisted, irregular
  conditions, known source error).
- **Not rejected by has.hr:** it isn't in `RECORD_NOT_ACCEPTED`, the results
  has.hr's season tables list but its record lists reject.
- **Age:** the athlete fits the category's age.

On a tie, the **earlier** mark keeps the record.

## Relays

- **Which club:** a relay counts for a club when any runner was on its
  roster. Before 2009 has.hr lists no runners, so the club comes from the team
  name (`race.club_id`).
- **Which category:** a relay fits a category if all runners' ages fit, or if
  that category's age-group tables list it (`race.age_groups`, table above).
- **National teams never count:** national/regional team relays
  ("REPREZENTACIJA HRVATSKE") aren't run for a club.
- **Mixed relays** appear in both the men's and women's lists, like on has.hr.

## Hand timing

For events up to 400 m, has.hr lists a hand time (one decimal) on its own
line under the electronic record rather than comparing the two. We do the
same: "100 m (ručno)". It's only shown when it's faster than the electronic
record. Longer events timed to a tenth are ordinary records.

## Checking against has.hr

`python -m tools.check_records` compares our national records (the same
function over the whole database) with has.hr's lists. has.hr is always
right, so every difference is a fix on our side. See
[Operations](operations.md#checking-records-against-hashr).
