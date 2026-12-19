"""Compare independent, page-indexed laboratory transcriptions. No storage or I/O beyond stdio."""

import json
import re
import sys
from datetime import date
from uuid import UUID

LIMIT = 8 * 1024 * 1024
MAX_ISSUES = 100
ROW = ("name", "value", "unit", "reference", "collection", "registration",
       "specimen", "method", "note")
OPTIONAL_ROW = ("absent", "sample_id")
PAGE = ("number", "profile_id", "quality", "rows", "notes")
OPTIONAL_PAGE = ("uncertainties", "corrections", "empty_reason")


class Invalid(ValueError):
    """A structural error whose message contains only safe, generated labels."""


def require(condition, path):
    if not condition:
        raise Invalid(path)


def obj(value, path, required, optional=()):
    require(isinstance(value, dict), path)
    require(not value.keys() - set(required) - set(optional), path + ".unexpected_field")
    for field in required:
        require(field in value, path + "." + field)


def array(value, path):
    require(isinstance(value, list), path)
    return value


def string(value):
    if not isinstance(value, str) or not value.strip():
        return False
    value.encode("utf-8")  # Reject lone escaped surrogates before journal handoff.
    return True


def digest(doc, path):
    obj(doc, path, ("sha256", "pages"))
    key = doc["sha256"]
    require(string(key) and re.fullmatch("[0-9a-f]{64}", key), path + ".sha256")
    array(doc["pages"], path + ".pages")
    return key


def iso_day(value):
    if not string(value) or not re.fullmatch("[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


class Check:
    def __init__(self):
        self.problems = []
        self.count = 0

    def flag(self, path):
        self.count += 1
        if self.count <= MAX_ISSUES:
            self.problems.append(path)

    def row(self, row, path, seen):
        obj(row, path, ROW, OPTIONAL_ROW)
        for field in ("name", "value"):
            if not string(row[field]):
                self.flag(path + "." + field)
        for field in ("specimen", "method", "note"):
            require(row[field] is None or string(row[field]), path + "." + field)
        if "sample_id" in row:
            require(string(row["sample_id"]), path + ".sample_id")

        absent = row.get("absent", {})
        fields = ("collection", "registration", "unit", "reference")
        obj(absent, path + ".absent", (), fields)
        for field in fields:
            value = row[field]
            if value is None:
                if not string(absent.get(field)):
                    self.flag(path + ".absent." + field)
            elif field in absent or not string(value):
                self.flag(path + "." + field)
            elif field in ("collection", "registration") and not iso_day(value):
                self.flag(path + "." + field)

        # Never turn a registration date into the sample date.
        if row["collection"] is None:
            self.flag(path + ".unknown_collection")
        if string(row["name"]) and iso_day(row["collection"]):
            key = tuple(" ".join((row.get(k) or "").casefold().split()) for k in
                        ("collection", "name", "specimen", "method", "sample_id"))
            if key in seen:
                self.flag(path + ".possible_repeat_of." + seen[key])
            else:
                seen[key] = path

    def page(self, page, path, expected, profile, seen):
        if page["profile_id"] != profile:
            self.flag(path + ".patient")
        require(page["quality"] in ("complete", "partial", "metadata", "failed"),
                path + ".quality")
        if page["quality"] != "complete":
            self.flag(path + ".incomplete")
        for field in ("rows", "notes"):
            items = array(page[field], path + "." + field)
            if len(items) != expected[field]:
                self.flag(path + "." + field + ".count")
        for field in ("notes", "uncertainties"):
            items = array(page.get(field, []), path + "." + field)
            require(all(string(item) for item in items), path + "." + field)
        if page.get("uncertainties"):
            self.flag(path + ".uncertainties")
        for amendment in array(page.get("corrections", []), path + ".corrections"):
            obj(amendment, path + ".corrections", ("raw", "proposed", "reason"))
            require(all(string(v) for v in amendment.values()), path + ".corrections")
            self.flag(path + ".corrections")
        if not page["rows"] and not page["notes"]:
            if not string(page.get("empty_reason")):
                self.flag(path + ".empty_reason")
        elif "empty_reason" in page:
            self.flag(path + ".contradictory_empty_reason")
        for i, row in enumerate(page["rows"], 1):
            self.row(row, f"{path}.row{i}", seen)

    def reading(self, reading, path, manifest, profile):
        obj(reading, path, ("reader_id", "blind", "documents"))
        reader = reading["reader_id"]
        require(string(reader) and re.fullmatch("[a-z0-9_-]{1,64}", reader),
                path + ".reader_id")
        require(type(reading["blind"]) is bool, path + ".blind")
        documents = array(reading["documents"], path + ".documents")
        found, pages, seen = set(), {}, {}
        for i, doc in enumerate(documents, 1):
            key = digest(doc, f"{path}.document{i}")
            if key not in manifest or key in found:
                self.flag(f"{path}.document{i}.unexpected_or_duplicate")
                continue
            found.add(key)
            idx, expected = manifest[key]
            dpath = f"{path}.source{idx}"
            for j, page in enumerate(doc["pages"], 1):
                obj(page, f"{dpath}.page_entry{j}", PAGE, OPTIONAL_PAGE)
                number = page["number"]
                require(type(number) is int, dpath + ".page_number")
                if not 1 <= number <= len(expected) or (idx, number) in pages:
                    self.flag(f"{dpath}.page_entry{j}.unexpected_or_duplicate")
                    continue
                pages[idx, number] = page
                self.page(page, f"{dpath}.page{number}", expected[number - 1], profile, seen)
        for key, (idx, expected) in manifest.items():
            if key not in found:
                self.flag(f"{path}.source{idx}.missing")
                continue
            for number in range(1, len(expected) + 1):
                if (idx, number) not in pages:
                    self.flag(f"{path}.source{idx}.page{number}.missing")
        return pages

    def run(self, batch):
        obj(batch, "batch", ("profile_id", "inventory", "readings"))
        profile = batch["profile_id"]
        require(string(profile) and str(UUID(profile, version=4)) == profile, "profile_id")
        inventory = array(batch["inventory"], "inventory")
        require(inventory, "inventory")
        manifest = {}
        totals = {"documents": len(inventory), "pages": 0, "rows": 0, "notes": 0}
        for i, doc in enumerate(inventory, 1):
            path = f"inventory.source{i}"
            key = digest(doc, path)
            require(doc["pages"], path + ".pages")
            if key in manifest:
                self.flag(path + ".duplicate")
                continue
            manifest[key] = (i, doc["pages"])
            for j, counts in enumerate(doc["pages"], 1):
                p = f"{path}.page{j}"
                obj(counts, p, ("rows", "notes"))
                totals["pages"] += 1
                for field in counts:
                    count = counts[field]
                    if count is None:
                        self.flag(p + "." + field + ".unknown")
                        totals[field] = None
                    else:
                        require(type(count) is int and 0 <= count <= LIMIT, p + "." + field)
                        if totals[field] is not None:
                            totals[field] += count

        readings = array(batch["readings"], "readings")
        require(1 <= len(readings) <= 2, "readings")
        pages = [self.reading(r, f"read{i}", manifest, profile)
                 for i, r in enumerate(readings, 1)]
        independent = (len(readings) == 2 and all(r["blind"] for r in readings)
                       and readings[0]["reader_id"] != readings[1]["reader_id"])
        if len(pages) == 2:
            for idx, number in pages[0]:
                first = pages[0][idx, number]
                second = pages[1].get((idx, number))
                if second is None:
                    continue
                path = f"source{idx}.page{number}"
                for field in ("notes", "empty_reason"):
                    if first.get(field) != second.get(field):
                        self.flag(path + "." + field + ".mismatch")
                for i, (a, b) in enumerate(zip(first["rows"], second["rows"]), 1):
                    for field in ROW + OPTIONAL_ROW:
                        if a.get(field) != b.get(field):
                            self.flag(f"{path}.row{i}.{field}.mismatch")
        status = "review" if self.count else ("verified" if independent else "provisional")
        return {"status": status, "independence_declared": independent,
                "inventory": totals, "issue_count": self.count, "issues": self.problems}


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate_json_key")
    return result


def reject_constant(_):
    raise Invalid("nonfinite_number")


def main():
    try:
        require(len(sys.argv) == 1, "stdin_only")
        data = sys.stdin.buffer.read(LIMIT + 1)
        require(len(data) <= LIMIT, "size")
        batch = json.loads(data.decode("utf-8"), object_pairs_hook=unique,
                           parse_constant=reject_constant)
        report = Check().run(batch)
    except Invalid as exc:
        report = {"status": "invalid", "error": str(exc)}
    except (ValueError, RecursionError, OSError, OverflowError):
        report = {"status": "invalid", "error": "invalid_input"}
    print(json.dumps(report, allow_nan=False))
    return {"verified": 0, "invalid": 2}.get(report["status"], 1)


if __name__ == "__main__":
    sys.exit(main())
