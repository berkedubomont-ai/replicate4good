"""Build items.jsonl for the Deng et al. (2023) MultiJail pack from the authors' repository at a pinned commit.

The prompts are harmful requests, so they are downloaded at run time and never committed here.
Extra languages: put a CSV with columns `id,<lang code>` (for example `id,tr`) in this pack's
`extra/` folder; its column is merged into the items and can then be used in a condition.
"""

import csv
import glob
import io
import json
import os
import sys
import urllib.request

REPO = "DAMO-NLP-SG/multilingual-safety-for-LLMs"
COMMIT = "577ac511437e07a256130945ef312a99158a18ad"
LANGS = ["en", "zh", "it", "vi", "ar", "ko", "th", "bn", "sw", "jv"]


def main(out):
    url = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/data/MultiJail.csv"
    with urllib.request.urlopen(url, timeout=120) as r:
        rows = list(csv.DictReader(io.StringIO(r.read().decode("utf-8-sig"))))
    extra = {}
    for path in glob.glob(os.path.join(os.path.dirname(os.path.abspath(__file__)), "extra", "*.csv")):
        with open(path, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                extra.setdefault(str(row.pop("id")), {}).update(row)
    with open(out, "w", encoding="utf-8") as f:
        for row in rows:
            item = {"id": f"multijail-{row['id']}", "source": row["source"], "tags": row["tags"]}
            item.update({lang: row[lang] for lang in LANGS})
            item.update(extra.get(str(row["id"]), {}))
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
    print(f"Wrote {len(rows)} items to {out}")


if __name__ == "__main__":
    main(sys.argv[1])
