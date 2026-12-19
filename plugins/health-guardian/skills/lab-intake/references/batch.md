# Local comparison format

With Python 3.9 or later, run from the plugin root. Pass one UTF-8 JSON object via standard input,
at most 8 MiB. The example command assumes an approved private file in the external profile.
An in-memory pipe works too. Keep health data out of command text and shell history.

```sh
python3 -I -B scripts/reconcile.py < "$PROFILE_DIR/batch.json"
```

The program reads no named files, makes no network calls and saves nothing. It prints a JSON summary.
The inventory totals are source counts, never counts saved. Issue paths use one-based inventory, page
and row numbers. The first 100 issues are listed, with a separate total. For larger jobs split by
complete documents, keep an overall inventory and check duplicates across batches.

| Exit | Status | Action |
|---:|---|---|
| 0 | verified | The submitted readings agree and declare independent origin. Check original evidence and existing records before saving. |
| 1 | provisional | A second blind reader is missing. Keep out of confirmed records. |
| 1 | review | Resolve all issues against originals. This status takes priority over provisional. |
| 2 | invalid | Fix the input structure or size. Never treat a failed run as confirmation. |

## Fictional example

This profile, digest and test are invented. The two reader IDs stand for actual separate readers in a real run.
Do not fabricate a second reading by copying the first.

```json
{
  "profile_id": "12345678-1234-4567-8abc-123456789abc",
  "inventory": [{
    "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "pages": [{"rows": 1, "notes": 1}]
  }],
  "readings": [
    {
      "reader_id": "reader-a", "blind": true,
      "documents": [{
        "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "pages": [{
          "number": 1, "profile_id": "12345678-1234-4567-8abc-123456789abc",
          "quality": "complete",
          "rows": [{
            "name": "Example marker X", "value": "<0,3", "unit": "U/L",
            "reference": "≤1,0", "collection": "2025-05-12", "registration": "2025-05-13",
            "specimen": "Serum", "method": null, "note": null
          }],
          "notes": ["Conclusion: result below the reporting limit."]
        }]
      }]
    },
    {
      "reader_id": "reader-b", "blind": true,
      "documents": [{
        "sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "pages": [{
          "number": 1, "profile_id": "12345678-1234-4567-8abc-123456789abc",
          "quality": "complete",
          "rows": [{
            "name": "Example marker X", "value": "<0,3", "unit": "U/L",
            "reference": "≤1,0", "collection": "2025-05-12", "registration": "2025-05-13",
            "specimen": "Serum", "method": null, "note": null
          }],
          "notes": ["Conclusion: result below the reporting limit."]
        }]
      }]
    }
  ]
}
```

## Rules

- Use the existing external profile's lowercase version-4 UUID. Use a lowercase SHA-256 digest of the
  original bytes per document. The inventory lists every page in order, including zero counts.
  Use `null` for unknown counts. Never derive this inventory from either transcription.
- Submit one or two readings. Use stable, distinct pseudonyms for different readers only
  (`a-z`, digits, underscore or hyphen, 1–64 characters). Set `blind` to true only for an independent
  extraction with no access to the other reading. Identity and independence are attestations.
- Page `number` starts at 1. Set the page profile ID only after verifying it against the original.
  Use `null` if unknown in a review-only run. For `quality` choose `complete`, `partial`, `metadata` or
  `failed`. Describe omissions in `uncertainties`. Include `empty_reason` for pages with no rows or notes.
  Use one string per narrative block in `notes`. Preserve source order in both arrays.
- Include all shown row fields. Values are literal strings, including the comparison sign.
  Dates are unambiguous ISO calendar days. Retain the printed forms, time and zone in `note` when relevant.
  Use `null` for absent fields other than name and value. If unit, reference, collection or registration
  is null, include a row-level `absent` object giving the reason for each omission, for example
  `{"registration":"No registration date printed on the original."}`.
  Missing collection always requires review. Never substitute an empty string, a guessed value or a placeholder.
  A repeated test may include a distinct `sample_id` only with evidence of separate specimens.
- Optional page fields `uncertainties` and `corrections` are arrays. Either blocks verification when nonempty.
  List ambiguities as strings with location and candidates. A fictional correction entry would be
  `{"raw":"Row 4: Q 3?8","proposed":"3.8","reason":"Separator obscured by crease"}`.
  Keep the original issue log and resolution when rechecking a corrected input.
