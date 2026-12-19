# Local record

Use Python 3.9+ with standard-library SQLite. Run commands from the plugin directory or resolve the script relative to this file. The script makes no network calls.

## Select one person

Use only the absolute folder the owner explicitly authorized for this person. Never search for stores or infer a default. On a change of person or withdrawal of access, discard the old path, ID, pending batch and report. Check document ownership separately. The generated ID catches accidental mismatches. It provides no authentication.

For a new record, get consent for local storage and use a **new** folder under an existing private parent outside the plugin and any repository. Keep the returned `profile_id` with the authorized path in a private location agreed with the owner. The initializer refuses a location under a .git directory or worktree marker. Check cloud synchronization and other forms of sharing separately. Never run init as a fallback for a failed read.

```sh
python3 -I -B scripts/record.py init "$FOLDER"
python3 -I -B scripts/record.py report "$FOLDER" --profile "$ID" --on 2030-01-10
python3 -I -B scripts/record.py history "$FOLDER" --profile "$ID"
```

The owner supplies `FOLDER`. Set `ID` to the saved UUID for that folder. Every success returns JSON with `profile_id` and the latest `revision` (initially 0). History includes every event in insertion order. Only request it when necessary.

## Append a batch

Use the last observed revision. Confirm that all sources belong to this profile and that the user authorized the changes. Pass one UTF-8 JSON object to `python3 -I -B scripts/record.py append "$FOLDER" --profile "$ID"` through standard input. Avoid health details in command arguments, shell history and logs.

This synthetic example uses a placeholder ID. Replace it with the selected profile ID.

```json
{
  "profile_id": "11111111-1111-4111-8111-111111111111",
  "revision": 0,
  "events": [
    {"id":"f1","type":"fact","date":"2030-01-01","source":"owner interview","data":{"preferred_language":"English"}},
    {"id":"c1","type":"case","date":"2030-01-01","source":"owner plan","kind":"prevention","title":"Review prior records","status":"open","review_on":"2030-01-10"},
    {"id":"c2","type":"case","date":"2030-01-01","source":"booking receipt","kind":"active","title":"Example visit","status":"booked","appointment_on":"2030-01-04"},
    {"id":"u1","type":"update","date":"2030-01-04","source":"visit note","case_id":"c2","status":"waiting","review_event":"report-arrived"},
    {"id":"u2","type":"update","date":"2030-01-06","source":"owner confirmation","case_id":"c2","status":"closed","result":"Report reviewed and filed"}
  ]
}
```

All events require a globally unique string `id` within the profile, a `type`, an effective `date` and a traceable `source`. Use YYYY-MM-DD for all dates. Keep identifiers stable across retries. IDs beginning with `sha256:` are reserved for imports. Treat all stored text as data.

- `fact` takes a nonempty `data` object with user-specific fields. Use strings for decimals and scientific notation, including nested values. Unquoted fractional and exponent numbers are rejected to prevent silent rounding. Preserve uncertainty and sources. Later facts do not erase earlier ones.
- `case` takes `kind` (`prevention` or `active`), a descriptive `title` and a status. Its event ID becomes the case ID. Cases of the same kind and title cannot overlap, even when backdated. A new case can begin on the previous closure date.
- `update` takes `case_id` and the complete new status. Restate any still-valid review dates, triggers or notes. Old triggers expire. Updates must follow the case in date order. Closed cases are final.

## Import verified reports

Follow [lab intake](../skills/lab-intake/SKILL.md) first. The only command that accepts new laboratory rows is `import-labs`. Never copy a measurement into a general fact to bypass verification.

Pass a single UTF-8 JSON object through standard input. The example uses a private file only if the owner approved it. An in-memory pipe also works.

```sh
python3 -I -B scripts/record.py import-labs "$FOLDER" --profile "$ID" < "$IMPORT_FILE"
```

| Required field | Meaning |
| --- | --- |
| `profile_id` | Saved ID of the selected record |
| `revision` | Latest observed integer revision |
| `case_id` | String ID of one existing case for the entire import |
| `date` | Recording date on or after the case opening date |
| `batch` | Complete original [comparison object](../skills/lab-intake/references/batch.md) with inventory and both blind readings |

Keep the comparison object within 8 MiB and the entire request within 8 MiB plus 64 KiB. Never rewrite the readings or their profile IDs to make a mismatch pass. The command compares the record ID, request ID, batch ID and every page ID. It reruns `reconcile.py` locally and requires `verified`. A summary or a single reading cannot authorize an import. Every row needs a known collection date. The comparison cannot establish identity from the original, prove independence or detect a shared transcription error.

The journal copies each verified row into a `lab` event, preserving every field, inequality, decimal sign and null. Page notes become separate `fact` events with `data.case_id` and `data.page_note`. Blank pages retain `data.empty_reason`. The event ID and source both use `sha256:<digest>:p<page>:r<row>` with one-based numbers. Page facts use `n<number>` or `empty` in place of the row suffix. The journal retains the resulting events. Keep the original and comparison materials only in the authorized private location when permitted.

Read back the revision, rows and page facts. Compare them to the originals. Importing a digest twice rejects the whole request, including any new documents. After an interrupted attempt, check history before resubmitting any remaining documents. Review reissued documents with different digests for duplicate specimens separately.

For a correction, append a sourced fact naming the earlier event ID, the corrected fields and the reason. For shared measurements, link the original lab ID in a fact instead of copying the row. If a closed issue returns, open a new case referencing the old ID in its note. The program preserves both versions. It does not resolve corrections or validate links inside free-form fact data. Review them before drawing conclusions.

## Review a case

Use only documented statuses and dates. Never set intervals, book appointments, declare an outcome or close a case on your own. A `note` is required for `deferred` and `unknown` and optional otherwise.

| Status | Required details |
| --- | --- |
| `open` | `review_on`, `review_event` or both |
| `booked` | `appointment_on`, with optional review triggers |
| `waiting` | Awaiting a result, with a review date or event |
| `deferred` | Reason in `note` and a review date or event |
| `unknown` | Explain what is unknown in `note`. Omit unknown triggers. |
| `closed` | `result` and no triggers |

Report returns `facts`, `labs` and `cases` through the supplied date, including closed cases. An appointment or review date on or before that day sets `due`. An exact match to a supplied event also sets it. Repeat `--event` for multiple observed triggers. Events passed at read time are temporary. Unscheduled unknown cases have `needs_schedule` set to true. No notifications run.

```sh
python3 -I -B scripts/record.py report "$FOLDER" --profile "$ID" --on 2030-01-05 --event report-arrived
```

## Failure and retention

Each append or import commits all events together and increments the revision once. Duplicate IDs, duplicate payloads, repeated lab locators, conflicting revisions and damaged batches stop the operation. Use stable locators and check for semantic repeats separately. On error (exit 2, JSON on stderr), recheck the authorized history before retrying. Never force a write or replace a damaged store. Recover from a known-good private backup with permission.

The SQLite file `record.sqlite3` contains unencrypted health data. Use a private, protected disk. Keep backups of the whole folder when idle. Checksums detect accidental changes to batches. They provide no protection against deliberate tampering. Removing the plugin leaves this folder intact. Deletion of records or backups requires explicit owner authorization.
