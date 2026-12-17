# Vendor Link

A supplier's registration points to one company. Its tax number points to another.
Which record should receive the purchase history?

Vendor Link compares a batch of supplier rows with a fixed registry. It reports
conflicting evidence and ranks alternatives for review. It never writes links
back to the registry.

## Run the example

Use Python 3.11+ and a disposable PostgreSQL 17 database. Set the usual libpq
connection variables (`PGHOST`, `PGPORT`, `PGUSER`, `PGDATABASE`) for your local
database. Enable [pg_trgm](https://www.postgresql.org/docs/17/pgtrgm.html) once
as the database owner. The CLI needs permission to create temporary tables.

```sh
psql -v ON_ERROR_STOP=1 -c 'CREATE EXTENSION IF NOT EXISTS pg_trgm'
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python vendor_link.py examples/registry.json examples/incoming.json
python evaluate.py
python -m unittest -v
```

The CLI prints one JSON object per input row. Look for `split` in the output.

```json
{
  "rule": "vendor-v1",
  "row": "split",
  "owners": {"registration": ["v01"], "tax": ["v02"]},
  "suggestions": [
    {"vendor": "v02", "similarity": 1.0},
    {"vendor": "v01", "similarity": 0.625}
  ],
  "decision": "CONFLICT",
  "reason": "split_identifiers",
  "vendor": null
}
```

The name points to v02. Resolve the registration discrepancy with the source
before accepting a link. The output preserves every identifier owner even when
the name search returns fewer candidates.

## Decision rules

| Decision | Evidence |
| --- | --- |
| CONFLICT | An identifier has multiple owners, two identifiers select different owners, or a supplied value contradicts the selected vendor's stored value. |
| MATCH | At least one identifier is supplied, all supplied identifiers resolve uniquely to the same vendor, and its official name or an alias agrees after normalization. |
| REVIEW | An identifier lacks corroboration, the selected vendor lacks a supplied identifier, or only name candidates are available. |
| NO_MATCH | Neither identifiers nor the name search found a candidate in this country. |

The rules assume reliable registry identifiers. A copied name **and** identifier
can still fool them. Shared tax numbers go to investigation even when a registration
looks unique. This quarantines affected rows while unrelated suppliers can still
be linked. If the identifier owner has a different name, `competing_name` means
another vendor has the exact normalized name or alias. A plain `name_disagreement`
means there was no such alternative. Both require review.

There is no cross-border inference, parent-company grouping or model API.

## Inputs

Use the [registry](examples/registry.json) and [incoming rows](examples/incoming.json)
as templates. Each file is a nonempty JSON array. Use unique row IDs of 1 to 64
ASCII letters, digits, underscores or hyphens. Only registry rows may have an
`aliases` array. Use nonempty names of at most 250 characters.

- `country` is the two-letter uppercase registration jurisdiction. The same number
  in two jurisdictions represents two independent identifiers.
- `ids` accepts `registration` and `tax`. Keep leading zeros. Use strings of up
  to 48 uppercase ASCII letters, digits or hyphens with an alphanumeric first
  character. Omit missing keys or supply `{}`. The parser rejects common placeholders
  including UNKNOWN, NONE, NULL, NA, N-A and strings of zeros and hyphens.
- Names undergo Unicode NFKC normalization and case folding. Punctuation separates
  words. A trailing BV, B.V., Ltd or LLC is removed. This small suffix list can
  collapse distinct names. Similarity alone never authorizes a link.

The CLI validates the entire batch before emitting decisions. Invalid input or a
database failure exits nonzero. REVIEW and CONFLICT are ordinary results.
Output contains row keys rather than raw tax or registration values. Use opaque
keys and a trusted database. Normalized names are sent to PostgreSQL.

## What does caution cost?

The [20 invented cases](examples/labels.json) include 16 known links and four
rows with no registry counterpart. Labels are used only by the evaluator.

| Policy | Correct links | False links | Precision | Recall |
| --- | ---: | ---: | ---: | ---: |
| First unique identifier, registration first | 11 | 2 | 84.6% | 68.8% |
| Highest name score, abstain on ties | 12 | 1 | 92.3% | 75.0% |
| Vendor Link | 6 | 0 | 100% | 37.5% |

Precision counts correct links among accepted links. Recall counts them among
all 16 known links. The guarded policy sends eight rows to review, flags four
conflicts and finds no candidate for two. A registry rename (`renamed`) costs
one automatic link. A copied registration (`copied`) shows why the extra check
can help. These are regression examples, not estimates of accuracy on real data.

## Search and limits

PostgreSQL searches a temporary table of names and aliases with a trigram GIN
index and an exact lookup index. Each vendor gets its best name score. The top
three at or above 0.4 are sorted by descending score, then exact name agreement,
then vendor ID in byte order.
The cutoff is a retrieval heuristic. Scores are rounded to four decimals and are
not probabilities. On this batch the name shortlist contains 15 of 16 true vendors.

The CLI keeps both files in memory and makes one search query per input row.
It suits offline investigations. For repeatable comparisons keep the source
snapshots, code version and database locale together. Before changing the rules,
evaluate against separate adjudicated supplier records and inspect false links.
