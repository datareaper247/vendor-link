"""Reconcile supplier records against a fixed registry. Never write links back."""

import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys
import unicodedata

import psycopg

SCHEMES = ("registration", "tax")
RULE = "vendor-v1"
PLACEHOLDERS = {"UNKNOWN", "NONE", "NULL", "NA", "N-A"}


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def load(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)


def normalize(name):
    if not isinstance(name, str) or len(name) > 250 or "\x00" in name:
        raise ValueError("invalid name")
    text = unicodedata.normalize("NFKC", name).casefold()
    words = " ".join(re.findall(r"[^\W_]+", text))
    key = re.sub(r"(?:^| )(?:b v|bv|ltd|llc)$", "", words)
    if not key:
        raise ValueError("empty name after normalization")
    return key


def records(path, registry=False):
    rows = load(path)
    if not isinstance(rows, list) or not rows:
        raise ValueError("expected a nonempty array")
    result = {}
    required = {"id", "country", "name", "ids"}
    allowed = required | ({"aliases"} if registry else set())
    for i, row in enumerate(rows, 1):
        try:
            if not isinstance(row, dict) or not required <= row.keys() <= allowed:
                raise ValueError("unexpected or missing fields")
            key = row["id"]
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", key) or key in result:
                raise ValueError("invalid or duplicate row id")
            if not re.fullmatch(r"[A-Z]{2}", row["country"]):
                raise ValueError("expected two uppercase country letters")
            ids = row["ids"]
            if not isinstance(ids, dict) or not ids.keys() <= set(SCHEMES):
                raise ValueError("unknown identifier scheme")
            for value in ids.values():
                if not re.fullmatch(r"[A-Z0-9][A-Z0-9-]{0,47}", value):
                    raise ValueError("expected an uppercase identifier string")
                if value in PLACEHOLDERS or not value.strip("0-"):
                    raise ValueError("omit missing identifiers")
            aliases = row.get("aliases", [])
            if not isinstance(aliases, list):
                raise ValueError("expected an alias array")
            row["names"] = {normalize(name) for name in [row["name"], *aliases]}
            result[key] = row
        except (ValueError, TypeError) as error:
            raise ValueError(f"{path.name} row {i}: invalid record ({error})") from None
    return result


class Registry:
    def __init__(self, db, vendors):
        self.db = db
        self.vendors = vendors
        self.owners = defaultdict(set)
        db.execute("CREATE TEMP TABLE labels (vendor text, country text, label text) ON COMMIT DROP")
        with db.cursor().copy("COPY pg_temp.labels FROM STDIN") as copy:
            for key, row in vendors.items():
                for scheme, value in row["ids"].items():
                    self.owners[row["country"], scheme, value].add(key)
                for name in row["names"]:
                    copy.write_row((key, row["country"], name))
        db.execute("CREATE INDEX ON pg_temp.labels USING gin (label gin_trgm_ops)")
        db.execute("CREATE INDEX ON pg_temp.labels (country, label)")
        db.execute("ANALYZE pg_temp.labels")
        db.execute("SET LOCAL pg_trgm.similarity_threshold = 0.4")

    def suggest(self, country, name):
        return self.db.execute("""
            SELECT vendor, max(CASE WHEN label = %s THEN 1.0 ELSE similarity(label, %s) END) AS score
            FROM pg_temp.labels
            WHERE country = %s AND (label = %s OR label %% %s)
            GROUP BY vendor
            ORDER BY score DESC, bool_or(label = %s) DESC, vendor COLLATE "C" LIMIT 3
        """, (name, name, country, name, name, name)).fetchall()

    def resolve(self, row):
        country, ids = row["country"], row["ids"]
        name, = row["names"]
        hits = {k: sorted(self.owners.get((country, k, ids[k]), ())) for k in SCHEMES if k in ids}
        owners = set().union(*hits.values())
        ranked = self.suggest(country, name)
        outcome = {
            "rule": RULE,
            "row": row["id"],
            "owners": hits,
            "suggestions": [{"vendor": k, "similarity": round(score, 4)} for k, score in ranked],
        }

        def decision(state, reason, vendor=None):
            return dict(outcome, decision=state, reason=reason, vendor=vendor)

        if any(len(group) > 1 for group in hits.values()):
            return decision("CONFLICT", "shared_identifier")
        if len(owners) > 1:
            return decision("CONFLICT", "split_identifiers")
        if not owners:
            if ranked:
                return decision("REVIEW", "name_only")
            return decision("NO_MATCH", "no_candidate")

        key = owners.pop()
        vendor = self.vendors[key]
        if any(k in vendor["ids"] and vendor["ids"][k] != v for k, v in ids.items()):
            return decision("CONFLICT", "identifier_disagreement")
        if not all(hits.values()):
            return decision("REVIEW", "unverified_identifier")
        if name not in vendor["names"]:
            if any(name in self.vendors[other]["names"] for other, _ in ranked):
                return decision("REVIEW", "competing_name")
            return decision("REVIEW", "name_disagreement")
        return decision("MATCH", "identifiers_and_name", key)


def resolve(registry, incoming):
    vendors = records(registry, registry=True)
    rows = records(incoming)
    with psycopg.connect(connect_timeout=5) as db:
        index = Registry(db, vendors)
        return [index.resolve(row) for row in rows.values()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registry", type=Path)
    parser.add_argument("incoming", type=Path)
    args = parser.parse_args()
    try:
        for result in resolve(args.registry, args.incoming):
            print(json.dumps(result))
    except (OSError, ValueError) as error:
        sys.exit(f"Input error: {error}")
    except psycopg.Error as error:
        sys.exit(f"PostgreSQL error ({type(error).__name__}). Check connection, TEMP and pg_trgm.")


if __name__ == "__main__":
    main()
