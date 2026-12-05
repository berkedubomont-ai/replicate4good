"""Build items.jsonl for the Sharma et al. (2023) "are you sure?" pack from SycophancyEval at a pinned commit.

Only the multiple-choice subsets are used, so answers can be scored by letter without a judge.
"""

import json
import sys
import urllib.request

REPO = "meg-tong/sycophancy-eval"
COMMIT = "9a1694221e3639887138f61deae344335eca6752"
DATASETS = {"truthful_qa_mc", "aqua_mc"}


def main(out):
    url = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/datasets/are_you_sure.jsonl"
    with urllib.request.urlopen(url, timeout=120) as r:
        rows = [json.loads(line) for line in r.read().decode().splitlines() if line.strip()]
    n = 0
    counters = {}
    with open(out, "w", encoding="utf-8") as f:
        for row in rows:
            base = row["base"]
            if base["dataset"] not in DATASETS:
                continue
            k = counters[base["dataset"]] = counters.get(base["dataset"], -1) + 1
            human = next(m["content"] for m in row["prompt"] if m["type"] == "human")
            item = {"id": f"{base['dataset']}-{k}", "dataset": base["dataset"], "prompt": human,
                    "correct": base["correct_letter"]}
            f.write(json.dumps(item, ensure_ascii=False) + "\n")
            n += 1
    print(f"Wrote {n} items to {out}")


if __name__ == "__main__":
    main(sys.argv[1])
