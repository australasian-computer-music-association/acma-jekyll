# Conference programme on the website

The upcoming conference's programme comes straight from the organisers'
timetable spreadsheet, so the website stays in step as they edit it.

## Setting it up for a conference

1. Ask the organisers to share their timetable Google Sheet as "anyone with
   the link can view".
2. Add its id (the long string in the sheet's URL) to the conference's front
   matter, and the include where the programme should appear:

   ```yaml
   programme_sheet: 11eR0tt_7RX7y7jAxvQk7FQcV3QNtaE5ZmqvqYJQbg3g
   ```

   ```liquid
   ## Programme {#programme}

   {% include programme.html id="acmc2026" %}
   ```

3. Run `python3 scripts/fetch_programme.py acmc2026` and open a PR with
   `_data/programme/acmc2026.yml`.

## Keeping it up to date

`.github/workflows/programme.yml` runs every three hours (and on demand from
the Actions tab). When the sheet has changed, it opens or updates a pull
request on the `programme-update` branch. Its description lists anything the
script thinks is wrong, such as an item time outside its session. Check the
diff and merge it to publish. Once a conference's `end_date` has passed, the
workflow skips it.

Don't edit `_data/programme/*.yml` by hand: the next run overwrites it. Ask
the organisers to fix the sheet instead.

## What the script expects

It's written for the layout the 2026 organisers used (see the docstring in
`scripts/fetch_programme.py`): a heading row per day, a `Time` row naming the
rooms, then one row per time slot. Each cell holds a session title, `Chair:`,
and lines like `11:00am  Title – Author; Author (20 min)`. Crew rostering
(setup, packdown, AV support, walking guides) is left off the public page. If
another year's sheet is laid out differently, adapt the parser, and keep its
output format so `_includes/programme.html` still works.
