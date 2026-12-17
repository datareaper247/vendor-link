"""Compare three decision policies on the hand-labelled example batch."""

from collections import Counter
import json
from pathlib import Path

from vendor_link import load, records, resolve

EXAMPLES = Path(__file__).parent / "examples"


def first_identifier(row):
    return next((ids[0] for ids in row["owners"].values() if len(ids) == 1), None)


def best_name(row):
    names = row["suggestions"]
    if not names or (len(names) > 1 and names[0]["similarity"] == names[1]["similarity"]):
        return None
    return names[0]["vendor"]


def metrics(rows, labels, choose):
    correct = 0
    wrong = []
    for row in rows:
        prediction = choose(row)
        if prediction is None:
            continue
        if prediction == labels[row["row"]]:
            correct += 1
        else:
            wrong.append(row["row"])
    accepted = correct + len(wrong)
    positives = sum(link is not None for link in labels.values())
    return {
        "correct": correct,
        "false_links": wrong,
        "precision": round(correct / accepted, 3) if accepted else None,
        "recall": round(correct / positives, 3) if positives else None,
    }


def evaluate():
    registry = EXAMPLES / "registry.json"
    rows = resolve(registry, EXAMPLES / "incoming.json")
    labels = load(EXAMPLES / "labels.json")
    vendors = records(registry, registry=True)
    if set(labels) != {row["row"] for row in rows} or any(
        key is not None and key not in vendors for key in labels.values()
    ):
        raise ValueError("labels must cover every input and reference known vendors")
    linked = [row for row in rows if labels[row["row"]] is not None]
    found = sum(any(s["vendor"] == labels[row["row"]] for s in row["suggestions"]) for row in linked)
    return {
        "rows": len(rows),
        "linked": len(linked),
        "decisions": Counter(row["decision"] for row in rows),
        "name_recall_at_3": round(found / len(linked), 3) if linked else None,
        "first_identifier": metrics(rows, labels, first_identifier),
        "best_name": metrics(rows, labels, best_name),
        "guarded": metrics(rows, labels, lambda row: row["vendor"]),
    }


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
