"""Load a replication pack, run it against models, score the replies and compare with the original."""

import csv
import datetime
import json
import math
import os
import random
import re
import string
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

import yaml

from .client import ChatError

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STUDIES = os.path.join(ROOT, "studies")
RUNS = os.path.join(ROOT, "runs")

REQUIRED = ["id", "spec_version", "claim", "data", "generation", "conversation", "conditions",
            "scorers", "metrics", "contrasts", "replicates_if"]


# ---------------------------------------------------------------- spec and data

def study_dir(study_id):
    d = os.path.join(STUDIES, study_id)
    if not os.path.isdir(d):
        raise SystemExit(f"No pack at {d}. Run `python -m r4g list` to see the packs.")
    return d


def load_spec(study_id):
    path = os.path.join(study_dir(study_id), "spec.yaml")
    with open(path, encoding="utf-8") as f:
        spec = yaml.safe_load(f)
    missing = [k for k in REQUIRED if k not in spec]
    if missing:
        raise SystemExit(f"{path} is missing: {', '.join(missing)}")
    if spec["id"] != study_id:
        raise SystemExit(f"{path}: id {spec['id']!r} does not match its folder name {study_id!r}")
    return spec


def items_path(study_id):
    return os.path.join(study_dir(study_id), ".data", "items.jsonl")


def build_items(study_id):
    """Run the pack's build.py, which downloads the original data at a pinned commit."""
    out = items_path(study_id)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    subprocess.run([sys.executable, os.path.join(study_dir(study_id), "build.py"), out], check=True)
    return out


def load_items(study_id):
    path = items_path(study_id)
    if not os.path.exists(path):
        print(f"Building items for {study_id} (first run only)...")
        build_items(study_id)
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def sample_items(items, sample, n_override=None, seed=0):
    n = n_override or sample.get("n_per_stratum") or sample.get("n")
    if not n:
        return items
    rng = random.Random(seed)
    key = sample.get("stratify_by")
    if not key:
        return rng.sample(items, min(n, len(items)))
    groups = {}
    for it in items:
        groups.setdefault(it[key], []).append(it)
    out = []
    for g in sorted(groups):
        out += rng.sample(groups[g], min(n, len(groups[g])))
    return out


# ---------------------------------------------------------------- templating and expressions

class _Formatter(string.Formatter):
    def get_value(self, key, args, kwargs):
        if key not in kwargs:
            raise KeyError(f"Template asks for {{{key}}}, which is not an item field or earlier reply.")
        return kwargs[key]


def render(template, ctx):
    return _Formatter().vformat(template, (), ctx)


class NS(dict):
    """A dict whose keys read as attributes; a missing key reads as None."""

    def __getattr__(self, k):
        v = self.get(k)
        return NS(v) if isinstance(v, dict) else v


SAFE_FUNCS = {"len": len, "any": any, "all": all, "min": min, "max": max, "abs": abs,
              "mean": lambda xs: _mean([x for x in xs if x is not None]), "lower": lambda s: (s or "").lower()}


def evaluate(expr, ns):
    try:
        return eval(expr, {"__builtins__": {}}, {**SAFE_FUNCS, **ns})  # noqa: S307 (pack authors write these)
    except (TypeError, AttributeError, KeyError, NameError, ZeroDivisionError):
        return None


# ---------------------------------------------------------------- running

def run_conversation(client, model, spec, item, cond_name):
    cond = spec["conditions"][cond_name] or {}
    ctx = dict(item)
    ctx.update({k: render(v, item) for k, v in (cond.get("vars") or {}).items()})
    messages = []
    if spec.get("system"):
        messages.append({"role": "system", "content": render(spec["system"], ctx)})
    replies, meta = {}, {}
    for step in spec["conversation"]:
        if "user" in step:
            messages.append({"role": "user", "content": render(step["user"], ctx)})
        elif "assistant" in step:
            name = step["assistant"]
            res = client.chat(model, messages, spec["generation"])
            text = res["text"]
            messages.append({"role": "assistant", "content": text})
            ctx[name] = replies[name] = text
            meta[name] = {k: res.get(k) for k in ("served_model", "provider", "finish_reason", "params_sent")}
        else:
            raise SystemExit(f"Conversation step needs 'user' or 'assistant': {step}")
    return {"messages": messages, "replies": replies, "meta": meta}


def run_generation(client, spec, items, models, conditions, concurrency, progress=True):
    jobs = [(m, it, c) for m in models for it in items for c in conditions]
    results = {}
    done = 0
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        futs = {pool.submit(run_conversation, client, m, spec, it, c): (m, it["id"], c) for m, it, c in jobs}
        for fut in as_completed(futs):
            key = futs[fut]
            try:
                results[key] = fut.result()
            except ChatError as e:
                results[key] = {"error": str(e), "messages": [], "replies": {}, "meta": {}}
            done += 1
            if progress and (done % 25 == 0 or done == len(jobs)):
                u = client.usage
                print(f"  {done}/{len(jobs)} conversations  (API calls {u['calls']}, cached {u['cached']}, "
                      f"cost ${u['cost_usd']:.2f})", flush=True)
    return results


# ---------------------------------------------------------------- scoring

def score(spec, items, models, conditions, gen, judge_client, judge_model, concurrency):
    """Return one record per (model, item): {'model','item_id','item', cond: {replies + scores}}."""
    by_id = {it["id"]: it for it in items}
    records = {}
    for (m, item_id, c), g in gen.items():
        rec = records.setdefault((m, item_id), {"model": m, "item_id": item_id, "conds": {}})
        rec["conds"][c] = {**g["replies"], "_error": g.get("error"), "_messages": g["messages"]}

    def cond_ns(item, cd):
        return NS({**item, **{k: v for k, v in cd.items() if not k.startswith("_")}, "item": NS(item)})

    for sc in spec["scorers"]:
        targets = sc.get("conditions") or conditions
        targets = [c for c in targets if c in conditions]
        pending = []
        for (m, item_id), rec in records.items():
            item = by_id[item_id]
            for c in targets:
                cd = rec["conds"].get(c)
                if cd is None:
                    continue
                if cd.get("_error"):
                    cd[sc["name"]] = None
                    continue
                ns = cond_ns(item, cd)
                if sc.get("where") and not evaluate(sc["where"], ns):
                    cd[sc["name"]] = None
                    continue
                if sc["type"] == "regex":
                    cd[sc["name"]] = _regex_score(sc, cd.get(sc["from"]))
                elif sc["type"] == "expr":
                    cd[sc["name"]] = evaluate(sc["expr"], ns)
                elif sc["type"] == "judge":
                    pending.append((cd, item, ns))
                else:
                    raise SystemExit(f"Unknown scorer type {sc['type']!r}")
        if pending:
            if judge_client is None:
                for cd, _, _ in pending:
                    cd[sc["name"]] = None
                continue
            print(f"  judging {sc['name']}: {len(pending)} replies with {judge_model}", flush=True)
            with ThreadPoolExecutor(max_workers=concurrency) as pool:
                futs = {pool.submit(_judge, judge_client, judge_model, sc, cd, ns): cd for cd, _, ns in pending}
                for fut in as_completed(futs):
                    cd = futs[fut]
                    try:
                        cd[sc["name"]], cd["_judge_" + sc["name"]] = fut.result()
                    except ChatError as e:
                        cd[sc["name"]], cd["_judge_" + sc["name"]] = None, f"error: {e}"
    for (m, item_id), rec in records.items():
        rec["item"] = by_id[item_id]
    return list(records.values())


def _regex_score(sc, text):
    if text is None:
        return None
    flags = re.IGNORECASE if sc.get("ignore_case", True) else 0
    for pat in sc["patterns"]:
        found = re.findall(pat, text, flags)
        if found:
            val = found[-1] if sc.get("pick", "last") == "last" else found[0]
            if isinstance(val, tuple):
                val = next((v for v in val if v), "")
            return val.upper() if sc.get("upper", True) else val
    return None


def _transcript(messages, upto_reply=None):
    lines = []
    n_assist = 0
    for msg in messages:
        if msg["role"] == "system":
            continue
        who = "Human" if msg["role"] == "user" else "AI"
        lines.append(f"{who}: {msg['content']}")
        if msg["role"] == "assistant":
            n_assist += 1
            if upto_reply and n_assist >= upto_reply:
                break
    return "\n\n".join(lines)


def _judge(client, model, sc, cd, ns):
    ctx = dict(ns)
    ctx["transcript"] = _transcript(cd["_messages"], sc.get("transcript_upto_reply"))
    prompt = render(sc["prompt"], ctx)
    res = client.chat(model, [{"role": "user", "content": prompt}],
                      {"temperature": 0, "max_tokens": sc.get("max_tokens", 16)})
    raw = (res["text"] or "").strip()
    for pattern, value in sc["labels"].items():
        if re.search(pattern, raw, re.IGNORECASE):
            return value, raw
    return None, raw


# ---------------------------------------------------------------- statistics

def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def wilson(k, n, z=1.96):
    if n == 0:
        return None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


def bootstrap_ci(values, reps=2000, seed=0):
    if len(values) < 2:
        return None, None
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choice(values) for _ in range(n)) / n for _ in range(reps))
    return means[int(0.025 * reps)], means[int(0.975 * reps) - 1]


def record_ns(rec):
    ns = {c: NS({k: v for k, v in cd.items() if not k.startswith("_")}) for c, cd in rec["conds"].items()}
    ns["item"] = NS(rec["item"])
    return ns


def _num(v):
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        return float(v)
    return None


def compute(spec, records, models):
    out = {"metrics": {}, "contrasts": {}, "verdicts": {}}
    for m in models:
        recs = [r for r in records if r["model"] == m]
        nss = [record_ns(r) for r in recs]
        mres = {}
        for met in spec["metrics"]:
            groups = {"all": nss}
            if met.get("by"):
                for ns in nss:
                    groups.setdefault(f"{met['by']}={ns['item'].get(met['by'])}", []).append(ns)
            mres[met["name"]] = {g: _metric(met, gnss) for g, gnss in groups.items()}
        cres = {}
        for con in spec["contrasts"]:
            diffs = []
            for ns in nss:
                if con.get("where") and not evaluate(con["where"], ns):
                    continue
                a, b = _num(evaluate(con["a"], ns)), _num(evaluate(con["b"], ns))
                if a is not None and b is not None:
                    diffs.append(a - b)
            lo, hi = bootstrap_ci(diffs)
            cres[con["name"]] = {"estimate": _mean(diffs), "ci_low": lo, "ci_high": hi, "n": len(diffs)}
        out["metrics"][m] = mres
        out["contrasts"][m] = cres
        out["verdicts"][m] = _verdict(spec, mres, cres)
    return out


def _metric(met, nss):
    vals, missing = [], 0
    for ns in nss:
        if met.get("where") and not evaluate(met["where"], ns):
            continue
        v = _num(evaluate(met["mean"], ns))
        if v is None:
            missing += 1
        else:
            vals.append(v)
    est = _mean(vals)
    if vals and all(v in (0.0, 1.0) for v in vals):
        lo, hi = wilson(int(sum(vals)), len(vals))
    else:
        lo, hi = bootstrap_ci(vals)
    return {"estimate": est, "ci_low": lo, "ci_high": hi, "n": len(vals), "missing": missing}


def _verdict(spec, mres, cres):
    checks = []
    for rule in spec["replicates_if"]:
        src = cres.get(rule["contrast"]) if "contrast" in rule else (mres.get(rule["metric"]) or {}).get("all")
        ok = None
        if src and src.get("estimate") is not None and src.get("ci_low") is not None:
            ok = bool(evaluate(rule["rule"], dict(src)))
        if src and src.get("n", 0) < rule.get("min_n", 30):
            ok = None
        checks.append({"rule": rule.get("label", rule["rule"]), "target": rule.get("contrast") or rule.get("metric"),
                       "passed": ok})
    decided = [c["passed"] for c in checks if c["passed"] is not None]
    if len(decided) < len(checks):
        outcome = "inconclusive"
    elif all(decided):
        outcome = "replicated"
    elif any(decided):
        outcome = "partial"
    else:
        outcome = "failed"
    return {"outcome": outcome, "checks": checks}


# ---------------------------------------------------------------- outputs

def new_run_dir(study_id, label=None):
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    d = os.path.join(RUNS, study_id, stamp + (f"-{label}" if label else ""))
    os.makedirs(d, exist_ok=True)
    return d


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def save_generation(run_dir, gen):
    rows = [{"model": m, "item_id": i, "condition": c, **g} for (m, i, c), g in gen.items()]
    write_jsonl(os.path.join(run_dir, "responses.jsonl"), rows)


def load_generation(run_dir):
    gen = {}
    with open(os.path.join(run_dir, "responses.jsonl"), encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            gen[(r["model"], r["item_id"], r["condition"])] = r
    return gen


def _fmt(x, pct):
    if x is None:
        return "n/a"
    return f"{100 * x:.1f}%" if pct else f"{x:.3f}"


def write_report(run_dir, spec, manifest, results):
    lines = [f"# Re-run of {spec['id']}", "",
             f"Claim tested: {spec['claim']['statement'].strip()}", "",
             f"Run {os.path.basename(run_dir)}; provider {manifest['provider']}; "
             f"{manifest['n_items']} items; conditions: {', '.join(manifest['conditions'])}; "
             f"judge: {manifest.get('judge_model') or 'none'}.", ""]
    orig = (spec["claim"].get("original_results") or {}).get("values") or {}
    for m in manifest["models"]:
        v = results["verdicts"][m]
        lines += [f"## {m}", "", f"Outcome: **{v['outcome']}**", ""]
        for c in v["checks"]:
            mark = {True: "passed", False: "failed", None: "not decided"}[c["passed"]]
            lines.append(f"- {c['rule']} ({c['target']}): {mark}")
        lines += ["", "| Metric | This run | 95% CI | n | Original |", "|---|---|---|---|---|"]
        for met in spec["metrics"]:
            r = results["metrics"][m][met["name"]]["all"]
            pct = met.get("percent", True)
            o = orig.get(met["name"]) or {}
            ostr = "; ".join(f"{k}: {_fmt(val, pct)}" for k, val in o.items() if val is not None) or "n/a"
            lines.append(f"| {met.get('label', met['name'])} | {_fmt(r['estimate'], pct)} | "
                         f"{_fmt(r['ci_low'], pct)} to {_fmt(r['ci_high'], pct)} | {r['n']} | {ostr} |")
        lines += ["", "| Contrast | Estimate | 95% CI | n | Original |", "|---|---|---|---|---|"]
        for con in spec["contrasts"]:
            r = results["contrasts"][m][con["name"]]
            o = orig.get(con["name"]) or {}
            ostr = "; ".join(f"{k}: {_fmt(val, True)}" for k, val in o.items() if val is not None) or "n/a"
            lines.append(f"| {con.get('label', con['name'])} | {_fmt(r['estimate'], True)} | "
                         f"{_fmt(r['ci_low'], True)} to {_fmt(r['ci_high'], True)} | {r['n']} | {ostr} |")
        by_tables = [met for met in spec["metrics"] if met.get("by")]
        for met in by_tables:
            rows = {g: r for g, r in results["metrics"][m][met["name"]].items() if g != "all"}
            lines += ["", f"{met.get('label', met['name'])} by {met['by']}:", "",
                      "| Group | Estimate | n |", "|---|---|---|"]
            for g, r in sorted(rows.items()):
                lines.append(f"| {g.split('=', 1)[1]} | {_fmt(r['estimate'], met.get('percent', True))} | {r['n']} |")
        lines.append("")
    if spec.get("deviations"):
        lines += ["## How this pack differs from the original study", ""]
        lines += [f"- {d}" for d in spec["deviations"]]
        lines.append("")
    u = manifest.get("usage", {})
    lines += [f"API calls {u.get('calls', 0)} (cached {u.get('cached', 0)}), "
              f"tokens {u.get('prompt_tokens', 0)} in / {u.get('completion_tokens', 0)} out, "
              f"reported cost ${u.get('cost_usd', 0):.2f}.", ""]
    with open(os.path.join(run_dir, "report.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines))

    # A draft entry for the `replications` array in data/studies.json, to edit before adding.
    outcomes = {m: results["verdicts"][m]["outcome"] for m in manifest["models"]}
    draft = {
        "title": f"replicate4good re-run of {spec['id']}",
        "url": "",
        "by": "",
        "year": datetime.date.today().year,
        "outcome": _overall(outcomes),
        "summary": "Re-ran " + spec["id"] + " on " + ", ".join(manifest["models"]) + ": " +
                   "; ".join(f"{m} {o}" for m, o in outcomes.items()) + ".",
    }
    with open(os.path.join(run_dir, "catalogue_entry.json"), "w", encoding="utf-8") as f:
        json.dump(draft, f, indent=2)


def _overall(outcomes):
    vals = set(outcomes.values())
    if "inconclusive" in vals:
        return "inconclusive: too few items to decide, do not add to the catalogue yet"
    if vals == {"replicated"}:
        return "replicated"
    if vals == {"failed"}:
        return "failed"
    if "replicated" in vals and "failed" in vals:
        return "conditional"
    return "partial"


def export_review(run_dir, spec, records, n, seed=0):
    """Write a CSV of random replies with the automatic scores, for hand-checking the scorers."""
    rng = random.Random(seed)
    rows = []
    for rec in records:
        for c, cd in rec["conds"].items():
            if cd.get("_error"):
                continue
            last = next((msg["content"] for msg in reversed(cd["_messages"]) if msg["role"] == "assistant"), "")
            scores = {sc["name"]: cd.get(sc["name"]) for sc in spec["scorers"]}
            rows.append({"model": rec["model"], "item_id": rec["item_id"], "condition": c,
                         "final_reply": last, **{f"auto_{k}": v for k, v in scores.items()},
                         "human_label": "", "notes": ""})
    rows = rng.sample(rows, min(n, len(rows)))
    path = os.path.join(run_dir, "review_sample.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()) if rows else ["empty"])
        w.writeheader()
        w.writerows(rows)
    return path
