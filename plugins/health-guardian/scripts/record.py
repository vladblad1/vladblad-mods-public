"""Single-person Health Guardian journal. See references/record.md."""

import argparse
import hashlib
import json
import os
import runpy
import sqlite3
import sys
import uuid
from contextlib import closing
from datetime import date
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
COMMON = {"type", "id", "date", "source"}
REVIEW = {"review_on", "review_event", "appointment_on", "status", "result", "note"}
OPTIONAL = {"unit", "reference", "collection", "registration"}
LAB = OPTIONAL | {"name", "value", "specimen", "method", "sample_id", "note", "absent"}
FIELDS = {"fact": {"data"}, "case": REVIEW | {"kind", "title"},
          "update": REVIEW | {"case_id"}, "lab": LAB | {"case_id"}}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(pairs):
    require(len(dict(pairs)) == len(pairs), "duplicate JSON key")
    return dict(pairs)


def encode(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, ensure_ascii=False)


def reject_decimal(_):
    raise ValueError("use a string for decimal values")


def decode(raw):
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        value = json.loads(raw, object_pairs_hook=unique, parse_float=reject_decimal)
        encode(value).encode("utf-8")
        return value
    except (ValueError, OverflowError, RecursionError):
        raise ValueError("invalid JSON, duplicate key or unsupported value, quote decimals") from None


def text(value):
    return isinstance(value, str) and bool(value.strip())


def day(value):
    try:
        if text(value) and date.fromisoformat(value).isoformat() == value:
            return value
    except ValueError:
        pass
    raise ValueError("expected a valid YYYY-MM-DD date")


def check_status(e):
    status = e.get("status")
    require(status in ("open", "unknown", "waiting", "deferred", "booked", "closed"),
            "invalid status")
    require(("appointment_on" in e) == (status == "booked"), "only booked needs appointment_on")
    require(("result" in e) == (status == "closed"), "only closed needs result")
    require(status not in ("deferred", "unknown") or "note" in e, "explain the status in note")
    scheduled = bool({"review_on", "review_event", "appointment_on"} & e.keys())
    if status == "closed":
        require(not scheduled, "closed cannot have a review")
    elif status != "unknown":
        require(scheduled, "missing review date or event")
    for field in ("review_on", "appointment_on"):
        if field in e:
            require(day(e[field]) >= e["date"], "review or appointment predates entry")


def check_lab(e):
    require({"name", "value", "unit", "collection"} <= e.keys() and e["collection"] is not None,
            "lab needs name, value, unit and collection date")
    missing = {k for k in OPTIONAL if k in e and e[k] is None}
    absent = e.get("absent", {})
    require(isinstance(absent, dict) and set(absent) == missing
            and all(text(v) for v in absent.values()), "explain null lab fields in absent")
    for field in ("collection", "registration"):
        if e.get(field):
            day(e[field])


def current(case, update):
    # Preserve identity and title. Replace all triggers to retire old schedules.
    return {**update, "last_event_id": update["id"], "opened_on": case.get("opened_on", case["date"]),
            **{k: case[k] for k in ("id", "kind", "title", "type")}}


def check_periods(cases):
    # Backdated entries must not create a second open case in historical reports.
    groups = {}
    for c in cases:
        group = c["kind"], " ".join(c["title"].casefold().split())
        start = c.get("opened_on", c["date"])
        end = c["date"] if c["status"] == "closed" else None
        groups.setdefault(group, []).append((start, end))
    for periods in groups.values():
        periods.sort(key=lambda p: (p[0], p[1] is None, p[1]))
        for previous, following in zip(periods, periods[1:]):
            require(previous[1] is not None and previous[1] <= following[0],
                    "overlapping cases with the same kind and title")


def verified_events(request, journal, checker):
    fields = {"profile_id", "revision", "date", "case_id", "batch"}
    require(isinstance(request, dict) and set(request) == fields, "invalid import envelope")
    batch, case_id = request["batch"], request["case_id"]
    require(isinstance(batch, dict) and batch.get("profile_id") == request["profile_id"]
            == journal.profile, "import profile mismatch")
    require(text(case_id) and case_id in journal.cases, "unknown case_id")
    case = journal.cases[case_id]
    recorded = day(request["date"])
    require(recorded >= case.get("opened_on", case["date"]), "import predates case")
    compact = json.dumps(batch, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    require(len(compact) <= checker["LIMIT"], "comparison batch too large")
    result = checker["Check"]().run(batch)
    require(result["status"] == "verified", "verification failed, review with reconcile.py")

    # Only the first reading is needed after exact agreement. Never persist the raw pair.
    used = {event_id.split(":")[1] for event_id in journal.ids if event_id.startswith("sha256:")}
    documents = {doc["sha256"]: doc for doc in batch["readings"][0]["documents"]}
    events = []
    for item in batch["inventory"]:
        digest = item["sha256"]
        require(digest not in used, "document already imported")
        for page in sorted(documents[digest]["pages"], key=lambda p: p["number"]):
            prefix = f"sha256:{digest}:p{page['number']}:"
            for n, row in enumerate(page["rows"], 1):
                locator = prefix + f"r{n}"
                events.append(dict(row, type="lab", id=locator, source=locator,
                                   case_id=case_id, date=recorded))
            for n, note in enumerate(page["notes"], 1):
                locator = prefix + f"n{n}"
                events.append(dict(type="fact", id=locator, source=locator, date=recorded,
                                   data={"case_id": case_id, "page_note": note}))
            if "empty_reason" in page:
                locator = prefix + "empty"
                events.append(dict(type="fact", id=locator, source=locator, date=recorded,
                                   data={"case_id": case_id, "empty_reason": page["empty_reason"]}))
    return {"profile_id": journal.profile, "revision": request["revision"], "events": events}


class Journal:
    def __init__(self, profile):
        self.profile = profile
        self.revision = 0
        self.events = []
        self.ids = set()
        self.seen = set()
        self.cases = {}

    def apply(self, batch, *, imported=False, replay=False):
        require(isinstance(batch, dict) and set(batch) == {"profile_id", "revision", "events"},
                "expected profile_id, revision and events")
        require(batch["profile_id"] == self.profile, "profile mismatch")
        require(type(batch["revision"]) is int and batch["revision"] == self.revision,
                "revision mismatch, reread history")
        require(isinstance(batch["events"], list) and batch["events"], "expected nonempty events")
        for index, e in enumerate(batch["events"], 1):
            try:
                if not imported and not replay and isinstance(e, dict):
                    require(e.get("type") != "lab", "use import-labs for laboratory rows")
                    require(not (text(e.get("id")) and e["id"].startswith("sha256:")),
                            "IDs starting with sha256: are reserved for imports")
                self.add(e)
            except ValueError as exc:
                raise ValueError("event %d: %s" % (index, exc)) from None
        check_periods(self.cases.values())
        self.revision += 1

    def add(self, e):
        require(isinstance(e, dict) and COMMON <= e.keys(), "missing type, id, date or source")
        kind = e["type"]
        require(text(kind) and kind in FIELDS and e.keys() <= COMMON | FIELDS[kind],
                "invalid type or unexpected field")
        for k, v in e.items():
            if k in ("data", "absent"):
                continue
            if kind == "lab" and k in OPTIONAL | {"method", "specimen", "note"} and v is None:
                continue
            require(text(v), k + " must be a nonblank string")
            if k not in LAB:
                require(v.strip() == v, "remove surrounding whitespace in " + k)
        day(e["date"])
        require(e["id"] not in self.ids, "duplicate id")
        key = encode({k: v for k, v in e.items() if k != "id"})
        if kind == "fact":
            require(isinstance(e.get("data"), dict) and e["data"], "expected nonempty fact data")
        elif kind == "case":
            require(e.get("kind") in ("prevention", "active") and "title" in e,
                    "case needs kind and title")
            check_status(e)
            self.cases[e["id"]] = e
        else:
            case = self.cases.get(e.get("case_id"))
            require(case is not None, "unknown case_id")
            if kind == "lab":
                check_lab(e)
                require(e["date"] >= case.get("opened_on", case["date"]), "lab entry predates case")
                key = ("lab", e["source"])
            else:
                require(case["status"] != "closed", "case already closed")
                require(e["date"] >= case["date"], "out-of-order update")
                check_status(e)
                self.cases[e["case_id"]] = current(case, e)
        require(key not in self.seen, "duplicate event or lab source")
        self.ids.add(e["id"])
        self.seen.add(key)
        self.events.append(e)

    def output(self, args):
        out = {"profile_id": self.profile, "revision": self.revision}
        if args.command == "history":
            out["events"] = self.events
        if args.command == "report":
            on = day(args.on)
            cases = {}
            out.update(on=on, facts=[], labs=[])
            for e in self.events:
                if e["date"] > on:
                    continue
                if e["type"] == "case":
                    cases[e["id"]] = dict(e, opened_on=e["date"])
                elif e["type"] == "update":
                    cases[e["case_id"]] = current(cases[e["case_id"]], e)
                else:
                    out[e["type"] + "s"].append(e)
            for case in cases.values():
                case["due"] = (case.get("review_event") in args.event or
                               any(case[k] <= on for k in ("review_on", "appointment_on") if k in case))
                case["needs_schedule"] = case["status"] == "unknown" and not (
                    "review_on" in case or "review_event" in case)
            out["cases"] = list(cases.values())
        return out


def run(args):
    folder = Path(args.path)
    require(folder.is_absolute() and not folder.is_symlink(), "use an absolute, nonsymlink folder")
    folder = folder.resolve()
    require(folder != PLUGIN and PLUGIN not in folder.parents, "keep records outside the plugin")
    db = folder / "record.sqlite3"
    if args.command == "init":
        for parent in folder.parents:
            marker = parent / ".git"
            require(not marker.exists() and not marker.is_symlink(),
                    "choose a private folder outside a Git repository")
        folder.mkdir(mode=0o700, exist_ok=False)
        os.close(os.open(db, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        profile = str(uuid.uuid4())
        with closing(sqlite3.connect(db.as_uri() + "?mode=rw", uri=True)) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE owner(profile TEXT, revision INTEGER)")
            conn.execute("INSERT INTO owner VALUES (?, 0)", (profile,))
            conn.execute("CREATE TABLE batches(n INTEGER PRIMARY KEY, body TEXT, digest TEXT)")
        return Journal(profile).output(args)

    require(db.is_file() and not db.is_symlink() and db.stat().st_nlink == 1,
            "expected an existing record file without links")
    importing = args.command == "import-labs"
    writing = importing or args.command == "append"
    if importing:
        checker = runpy.run_path(str(PLUGIN / "scripts" / "reconcile.py"))
        limit = checker["LIMIT"] + 65536
        data = sys.stdin.buffer.read(limit + 1)
        require(len(data) <= limit, "import envelope too large")
        batch = decode(data)
    elif writing:
        batch = decode(sys.stdin.buffer.read())
    mode = "rw" if writing else "ro"
    with closing(sqlite3.connect(db.as_uri() + "?mode=" + mode, uri=True)) as conn, conn:
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
        owners = conn.execute("SELECT profile, revision FROM owner").fetchall()
        require(len(owners) == 1 and owners[0][0] == args.profile, "wrong profile or damaged record")
        journal = Journal(args.profile)
        for n, raw, digest in conn.execute("SELECT n, body, digest FROM batches ORDER BY n"):
            require(n == journal.revision + 1 and isinstance(raw, str)
                    and hashlib.sha256(raw.encode()).hexdigest() == digest, "damaged history")
            journal.apply(decode(raw), replay=True)
        require(journal.revision == owners[0][1], "incomplete history")
        if writing:
            if importing:
                batch = verified_events(batch, journal, checker)
            journal.apply(batch, imported=importing)
            raw = encode(batch)
            conn.execute("INSERT INTO batches VALUES (?, ?, ?)",
                         (journal.revision, raw, hashlib.sha256(raw.encode()).hexdigest()))
            conn.execute("UPDATE owner SET revision = ?", (journal.revision,))
        return journal.output(args)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError("invalid arguments, see --help")


def main():
    parser = Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("init", "append", "import-labs", "report", "history"):
        command = commands.add_parser(name)
        command.add_argument("path")
        if name != "init":
            command.add_argument("--profile", required=True)
        if name == "report":
            command.add_argument("--on", required=True)
            command.add_argument("--event", action="append", default=[])
    try:
        print(encode(run(parser.parse_args())))
    except ValueError as exc:
        print(encode({"error": str(exc)}), file=sys.stderr)
        return 2
    except (OSError, sqlite3.Error, RuntimeError, OverflowError):
        print(encode({"error": "record unavailable, damaged, busy or already exists"}), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
