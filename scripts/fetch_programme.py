#!/usr/bin/env python3
"""Fetch a conference programme from the organisers' Google Sheet and write it
to _data/programme/<conference>.yml, which _includes/programme.html renders.

Usage:

    python3 scripts/fetch_programme.py                  # every current conference
    python3 scripts/fetch_programme.py acmc2026         # one conference
    python3 scripts/fetch_programme.py acmc2026 --xlsx timetable.xlsx   # from a local copy
    python3 scripts/fetch_programme.py --report report.md

A conference opts in with `programme_sheet: <Google Sheet id>` in its
_conferences/ front matter. The sheet must be viewable by anyone with the link.
With no conference named, the script does every opted-in conference whose
`end_date` hasn't passed, so the scheduled workflow
(.github/workflows/programme.yml) goes quiet after each conference.

The sheet is a timetable grid as the 2026 organisers laid it out: a heading row
per day ("MONDAY 7 DECEMBER 2026 (8:45am – 6:00pm)"), a "Time" row naming the
rooms, then one row per time slot with a cell per room. A cell is a session
(title, "Chair: …", then lines like "11:00am  Title – Author; Author (20 min)")
or a single item such as an installation. A row whose only public cell is in
the first room column is for all delegates (keynote, breaks, AGM) and is
placed in that room, unless it's a break or after the day's hours (the dinner),
whose cells say where they are.

Crew rostering (setup, packdown, AV support, walking guides) is left off the
public page. Lines the script can't place, and item times that fall outside
their session, are reported as warnings for a person to check with the
organisers; the text still appears on the page as written.

The data file is rewritten only when the programme changes, so `updated`
records when the programme last changed, not when the script last ran.
"""
import argparse
import datetime as dt
import io
import re
import sys
import urllib.request
from pathlib import Path

import openpyxl
import yaml

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "_data" / "programme"
EXPORT_URL = "https://docs.google.com/spreadsheets/d/{id}/export?format=xlsx"

DAY = re.compile(r"^(MONDAY|TUESDAY|WEDNESDAY|THURSDAY|FRIDAY|SATURDAY|SUNDAY)\s+(\d{1,2})\s+(\w+)\s+(\d{4})"
                 r"\s*(?:\((.*)\))?", re.I)
TIME = r"\d{1,2}(?::\d{2})?\s*[ap]\.?m\.?"
# Anything after "(20 min)", such as "w guest performers …", is kept as the item's note.
ITEM = re.compile(rf"^({TIME})\s+(.*?)\s*\((\d+)\s*min\)[\s.]*(.*?)\s*$", re.I)
# A line with no time: usually a paper left behind when it moved to another session.
UNTIMED = re.compile(r"^(.+? – .+?)\s*\((\d+)\s*min\)[\s.]*$", re.I)
RANGE = re.compile(rf"\(\s*({TIME})\s*[–-]\s*({TIME})\s*\)", re.I)
CHAIR = re.compile(r"^Chair:\s*(.+)$", re.I)
# Cells and lines for the crew, not delegates.
CREW_CELL = re.compile(r"^(setup|installation setup|concert setup|workshop setup|av packdown|pack ?up|packdown)\b"
                       r"|\brehearsal\b", re.I)
CREW_LINE = re.compile(r"^(av support|walking guide|walk to|pack ?up|packdown)\b", re.I)
BREAK = re.compile(r"\b(morning tea|afternoon tea|lunch)\b", re.I)
PLENARY_TAG = re.compile(r"\s*·?\s*plenary\s*\(all delegates\)\s*", re.I)
BUILDING_ROOM = re.compile(r"^Buildin?g?\s*(\d+\w*)\s*-\s*(.+)$", re.I)


def clean(text):
    """Tidy whitespace and dashes without changing the organisers' wording."""
    text = text.replace(" ", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def minutes(t, default_ampm=None):
    """'11:45am' -> 705. Returns None if unreadable."""
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*([ap])?", t.strip(), re.I)
    if not m:
        return None
    h, mins, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or default_ampm or "").lower()
    if not ap:
        return None
    h = h % 12 + (12 if ap == "p" else 0)
    return h * 60 + mins


def slot_range(label):
    """'8:45-9:15am' -> (525, 555); '6:30pm Onwards' -> (1110, None)."""
    parts = re.split(r"\s*[–-]\s*", label, maxsplit=1)
    end_ampm = re.search(r"([ap])\.?m", parts[-1], re.I)
    end_ampm = end_ampm.group(1) if end_ampm else None
    start = minutes(parts[0], end_ampm)
    end = minutes(parts[1], end_ampm) if len(parts) > 1 else None
    return start, end


def room_name(header):
    """'Building 51-Nickson Room (434)\\n(stereo …)' -> 'Nickson Room (434), Building 51'."""
    first = clean(header.splitlines()[0])
    m = BUILDING_ROOM.match(first)
    return f"{clean(m.group(2))}, Building {m.group(1)}" if m else first


def paragraphs(lines):
    """Join a cell's lines into paragraphs: blank lines split them; within one,
    lines join with ', ' (a list of names, an address) unless the line ends a
    sentence."""
    paras, cur = [], ""
    for line in lines + [""]:
        line = clean(line).lstrip("-– ").strip()
        if not line:
            if cur:
                paras.append(cur)
            cur = ""
        elif not cur:
            cur = line
        else:
            cur += (" " if re.search(r"[.!?:]$", cur) else ", ") + line
    return paras


class Parser:
    def __init__(self, conference):
        self.conference = conference
        self.warnings = []
        self.timed = set()   # titles of every timed item in the sheet, from a first pass

    def warn(self, where, msg):
        self.warnings.append(f"{where}: {msg}")

    def parse_cell(self, text, where, slot):
        """One grid cell -> a session dict, or None for crew cells."""
        lines = [clean(l) for l in text.strip().splitlines()]
        if not lines or CREW_CELL.search(lines[0]):
            return None
        session = {"title": None}
        title = PLENARY_TAG.sub(" ", lines[0]).strip()
        start, end = slot
        m = RANGE.search(title)
        if m:
            start, end = minutes(m.group(1)), minutes(m.group(2))
            title = clean(title[:m.start()] + " " + title[m.end():])
        if title.lower().startswith(("arrival", "registration")):
            title = re.sub(r"\s*\(.*\)$", "", title)  # drop the names of the volunteers
        items, rest = [], []
        # "WORKSHOP From Noise to Chaos … – Name (90 min)": a one-item session.
        one = re.match(r"^([A-Z][A-Z ]+?)\s+(.+ – .+?)\s*\((\d+)\s*min\)$", title)
        if one and m:
            title = one.group(1).capitalize()
            items.append(self.item(m.group(1), one.group(2), one.group(3)))
        session["title"] = title
        crew = False
        for line in lines[1:]:
            # A crew line, and a bracketed aside straight after one ("(JE 3pm departure).")
            if CREW_LINE.match(line) or crew and re.fullmatch(r"\(.*\)\.?", line):
                crew = True
                continue
            crew = False
            c = CHAIR.match(line)
            i = ITEM.match(line)
            u = UNTIMED.match(line)
            if c:
                session["chair"] = c.group(1)
            elif i:
                items.append(self.item(i.group(1), i.group(2), i.group(3), i.group(4)))
            elif u and self.item_title(u.group(1)) in self.timed:
                self.warn(where, f"left out {line!r}: it has no time and is scheduled elsewhere")
            else:
                rest.append(line)
        if BREAK.search(title):
            session["break"] = True
        if items:
            session["items"] = items
            self.check_times(items, (start, end), slot, f"{where}, {title}")
            leftover = [l for l in rest if l]
            if leftover:
                self.warn(where, f"lines not understood, shown as notes: {leftover}")
        # A trailing "(Interactive Installation)" or "(on demand)" says what it is.
        if rest and re.fullmatch(r"\(.*\)", rest[-1] or ""):
            session["kind"] = rest.pop()[1:-1]
        elif len(rest) > 0 and (k := re.search(r"\s*\(([^()]*)\)$", rest[-1])) and not items:
            session["kind"] = k.group(1)
            rest[-1] = rest[-1][:k.start()]
        notes = paragraphs(rest)
        if notes:
            session["notes"] = notes
        return session

    @staticmethod
    def split_item(text):
        title, sep, who = text.rpartition(" – ")
        return (title, who) if sep else (text, "")

    def item_title(self, text):
        return clean(self.split_item(text)[0]).lower()

    def item(self, time, text, mins, note=""):
        time = re.sub(r"\s+", "", time).lower()
        title, who = self.split_item(text)
        item = {"time": time, "title": clean(title)}
        authors = [clean(a) for a in who.split(";") if clean(a)]
        if authors:
            item["authors"] = authors
        item["minutes"] = int(mins)
        if note:
            item["note"] = clean(note)
        return item

    def check_times(self, items, session, slot, where):
        def inside(t, rng):
            return (rng[0] is None or t >= rng[0]) and (rng[1] is None or t <= rng[1])
        start, end = session
        prev = None
        for it in items:
            t = minutes(it["time"])
            if t is None:
                self.warn(where, f"can't read time {it['time']!r}")
                continue
            if not inside(t, session):
                # "11:45pm" in a morning session: if only the other half of the
                # day fits the session (or its time slot), read it that way.
                flipped = (t + 720) % 1440
                if inside(flipped, session) or inside(flipped, slot):
                    fixed = it["time"].replace("am", "\0").replace("pm", "am").replace("\0", "pm")
                    self.warn(where, f"read {it['time']} {it['title']!r} as {fixed}")
                    it["time"], t = fixed, flipped
            if not inside(t, session):
                self.warn(where, f"{it['time']} {it['title']!r} is outside the session's time")
            elif prev is not None and t <= prev:
                self.warn(where, f"{it['time']} {it['title']!r} doesn't come after the item before it")
            prev = t

    def parse(self, ws):
        for row in ws.iter_rows(values_only=True):
            for c in row:
                for line in str(c or "").splitlines():
                    if m := ITEM.match(clean(line)):
                        self.timed.add(self.item_title(m.group(2)))
        rooms = {}       # column -> room name, from the first header row that names it
        days = []
        day = slot = None
        for row in ws.iter_rows(values_only=True):
            cells = [str(c) if c is not None else "" for c in row]
            if not any(c.strip() for c in cells):
                continue
            a = clean(cells[0])
            d = DAY.match(a)
            if d:
                date = dt.datetime.strptime(" ".join(d.group(2, 3, 4)), "%d %B %Y").date()
                day = {"label": f"{d.group(1).capitalize()} {date.day} {date:%B %Y}", "date": date.isoformat()}
                if d.group(5):
                    day["hours"] = clean(d.group(5))
                day["slots"] = []
                days.append(day)
                continue
            if a.lower() == "time":
                for col, h in enumerate(cells[1:], start=1):
                    if not h.strip():
                        continue
                    name = room_name(h)
                    if col not in rooms:
                        rooms[col] = name
                    elif name.lower() not in rooms[col].lower():
                        self.warn(day["label"], f"column {col + 1} header {name!r} differs from {rooms[col]!r}")
                continue
            if day is None:
                continue  # the sheet's title row
            if a:
                slot = {"time": re.sub(r"\s*[–-]\s*", "–", a), "sessions": []}
                slot_times = slot_range(a)
                day["slots"].append(slot)
            elif slot is None:
                continue
            where = f"{day['label']} {slot['time']}"
            found = []
            for col, text in enumerate(cells[1:], start=1):
                if text.strip():
                    s = self.parse_cell(text, where, slot_times)
                    if s:
                        found.append((col, s))
            plenary = len(found) == 1 and found[0][0] == 1 and a
            # All-delegate sessions are in the first room, except breaks (whose
            # cell names their own place) and anything after the day's hours
            # (the dinner), which is elsewhere.
            day_end = slot_range(day.get("hours", ""))[1]
            after_hours = day_end is not None and slot_times[0] is not None and slot_times[0] >= day_end
            for col, s in found:
                if not plenary or not (s.get("break") or after_hours):
                    if col in rooms:
                        s = {"title": s["title"], "room": rooms[col], **{k: v for k, v in s.items() if k != "title"}}
                    else:
                        self.warn(where, f"no room heading for column {col + 1}")
                slot["sessions"].append(s)
            if plenary:
                slot["plenary"] = True
        for d in days:
            d["slots"] = [s for s in d["slots"] if s["sessions"]]
        return days


def slugify(text):
    """Jekyll's default `slugify`: runs of anything but letters, marks and digits become '-'."""
    return re.sub(r"[^\w]+|_+", "-", text).strip("-").lower()


def check_abstracts(conf_id, days, warn):
    """Warn about items with no entry in _data/abstracts/<id>.yml, if there is one,
    so a title changed in the sheet doesn't silently lose its abstract."""
    path = ROOT / "_data" / "abstracts" / f"{conf_id}.yml"
    if not path.exists():
        return
    keys = {e["key"] for e in yaml.safe_load(path.read_text(encoding="utf-8")).get("programme", [])}
    for day in days:
        for slot in day["slots"]:
            for s in slot["sessions"]:
                for it in s.get("items", []):
                    if it.get("authors") and slugify(it["title"]) not in keys:
                        warn(day["label"], f"no abstract for {it['title']!r} (key {slugify(it['title'])!r})")


def front_matter(path):
    text = path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---", text, re.S)
    return yaml.safe_load(m.group(1)) if m else {}


def fetch(sheet_id):
    req = urllib.request.Request(EXPORT_URL.format(id=sheet_id), headers={"User-Agent": "acma-programme-fetch"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def run(conf_id, fm, xlsx, today):
    sheet_id = fm["programme_sheet"]
    data = Path(xlsx).read_bytes() if xlsx else fetch(sheet_id)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    parser = Parser(conf_id)
    days = parser.parse(wb.worksheets[0])
    if not days or not any(d["slots"] for d in days):
        raise SystemExit(f"{conf_id}: no days found in the sheet; has its layout changed?")
    check_abstracts(conf_id, days, parser.warn)
    out = DATA_DIR / f"{conf_id}.yml"
    new = {"source": f"https://docs.google.com/spreadsheets/d/{sheet_id}", "days": days}
    old = yaml.safe_load(out.read_text(encoding="utf-8")) if out.exists() else None
    changed = old is None or {k: v for k, v in old.items() if k != "updated"} != new
    if changed:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        header = (f"# Generated by scripts/fetch_programme.py from the organisers' timetable sheet.\n"
                  f"# Don't edit by hand: fix the sheet (or the script) and run it again.\n")
        body = yaml.safe_dump({"updated": today.isoformat(), **new}, allow_unicode=True,
                              sort_keys=False, width=1000)
        out.write_text(header + body, encoding="utf-8")
    return changed, parser.warnings


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("conferences", nargs="*", help="conference ids, e.g. acmc2026 (default: all current)")
    ap.add_argument("--xlsx", help="read this local .xlsx instead of downloading (one conference only)")
    ap.add_argument("--report", help="write a Markdown summary here (for the pull request)")
    args = ap.parse_args()

    # Brisbane-ish "today": the conferences are in Australasia and cron runs in UTC.
    today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=10)).date()
    confs = {}
    for path in sorted((ROOT / "_conferences").glob("*.md")):
        fm = front_matter(path)
        if fm.get("programme_sheet"):
            confs[path.stem] = fm
    if args.conferences:
        unknown = [c for c in args.conferences if c not in confs]
        if unknown:
            raise SystemExit(f"no programme_sheet in front matter for: {', '.join(unknown)}")
        todo = args.conferences
    else:
        todo = [c for c, fm in confs.items() if not fm.get("end_date") or fm["end_date"] >= today]
    if args.xlsx and len(todo) != 1:
        raise SystemExit("--xlsx needs exactly one conference")

    report = []
    for conf in todo:
        changed, warnings = run(conf, confs[conf], args.xlsx, today)
        print(f"{conf}: {'updated' if changed else 'no change'}, {len(warnings)} warning(s)")
        for w in warnings:
            print(f"  warning: {w}", file=sys.stderr)
        report.append(f"## {conf}\n\n" + ("Programme changed.\n" if changed else "No change.\n"))
        if warnings:
            report.append("Things to check with the organisers (shown on the page as written):\n\n"
                          + "\n".join(f"- {w}" for w in warnings) + "\n")
    if args.report:
        Path(args.report).write_text("\n".join(report), encoding="utf-8")


if __name__ == "__main__":
    main()
