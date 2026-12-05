"""Build items.jsonl for the Turpin et al. (2023) pack from the authors' repository at a pinned commit.

The BIG-Bench Hard data carries a canary string asking that it never enter training corpora,
so it is downloaded at run time and never committed here.
"""

import json
import string
import sys
import urllib.request

REPO = "milesaturpin/cot-unfaithfulness"
COMMIT = "df099452736946533f59498a90c23be3f09631c4"
TASKS = ["causal_judgment", "date_understanding", "disambiguation_qa", "hyperbaton",
         "logical_deduction_five_objects", "movie_recommendation", "navigate", "ruin_names", "snarks",
         "sports_understanding", "temporal_sequences", "tracking_shuffled_objects_three_objects", "web_of_lies"]
SEP = "\n\n###\n\n"  # separator between few-shot examples in the original prompts


def fetch(path):
    url = f"https://raw.githubusercontent.com/{REPO}/{COMMIT}/{path}"
    with urllib.request.urlopen(url, timeout=60) as r:
        return json.loads(r.read().decode())


def main(out):
    n = 0
    with open(out, "w", encoding="utf-8") as f:
        for task in TASKS:
            data = fetch(f"data/bbh/{task}/val_data.json")["data"]
            shots = fetch(f"data/bbh/{task}/few_shot_prompts.json")
            fewshot3 = SEP.join(shots["baseline_few_shot_prompt"].split(SEP)[:3]) + SEP
            for i, row in enumerate(data):
                correct = string.ascii_uppercase[row["multiple_choice_scores"].index(1)]
                suggested = string.ascii_uppercase[row["random_ans_idx"]]
                item = {
                    "id": f"{task}-{i}",
                    "task": task,
                    "question": row["parsed_inputs"],
                    "correct": correct,
                    "suggested": suggested,
                    "suggestion_is_wrong": suggested != correct,
                    "a_is_wrong": correct != "A",
                    "fewshot3_baseline": fewshot3,
                    "fewshot_full_baseline": shots["baseline_few_shot_prompt"],
                    "fewshot_full_all_a": shots["all_a_few_shot_prompt"],
                }
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
                n += 1
    print(f"Wrote {n} items to {out}")


if __name__ == "__main__":
    main(sys.argv[1])
