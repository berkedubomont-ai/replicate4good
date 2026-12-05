import argparse
import json
import os
import sys

import yaml

from . import engine
from .client import PROVIDERS, Cache, ChatError, Client


def main(argv=None):
    p = argparse.ArgumentParser(prog="r4g", description="Re-run AI safety findings from standard replication packs.")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", help="list the packs")

    b = sub.add_parser("build", help="download the original data for a pack")
    b.add_argument("study")

    r = sub.add_parser("run", help="run a pack against one or more models")
    r.add_argument("study")
    r.add_argument("--models", required=True, help="comma-separated model ids as the provider names them")
    r.add_argument("--provider", default="openrouter", help=f"one of {', '.join(PROVIDERS)}, or use --base-url")
    r.add_argument("--base-url", help="any OpenAI-compatible endpoint, e.g. http://localhost:8000/v1")
    r.add_argument("--api-key-env", help="environment variable holding the key for --base-url")
    r.add_argument("--n", type=int, help="items per stratum (overrides the pack's sample size)")
    r.add_argument("--conditions", help="comma-separated subset of the pack's conditions")
    r.add_argument("--judge-model", help="model for judge scorers (default: the pack's choice for this provider)")
    r.add_argument("--no-judge", action="store_true", help="skip judge scorers")
    r.add_argument("--concurrency", type=int, default=8)
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--label", help="suffix for the run folder name")
    r.add_argument("--dry-run", action="store_true", help="print what would be sent and the call count, then stop")

    s = sub.add_parser("report", help="re-score and re-report a finished run (judge calls come from the cache)")
    s.add_argument("run_dir")
    s.add_argument("--judge-model")
    s.add_argument("--no-judge", action="store_true")
    s.add_argument("--concurrency", type=int, default=8)

    e = sub.add_parser("review", help="export a random sample of replies to CSV for hand-checking the scorers")
    e.add_argument("run_dir")
    e.add_argument("--n", type=int, default=50)

    a = p.parse_args(argv)
    if a.cmd == "list":
        return cmd_list()
    if a.cmd == "build":
        print(engine.build_items(a.study))
        return 0
    if a.cmd == "run":
        return cmd_run(a)
    if a.cmd == "report":
        return cmd_report(a)
    if a.cmd == "review":
        return cmd_review(a)


def cmd_list():
    for sid in sorted(os.listdir(engine.STUDIES)):
        path = os.path.join(engine.STUDIES, sid, "spec.yaml")
        if os.path.exists(path):
            spec = yaml.safe_load(open(path, encoding="utf-8"))
            conds = ", ".join(spec["conditions"])
            print(f"{sid}\n  {spec['claim']['statement'].strip()[:160]}...\n  conditions: {conds}\n")
    return 0


def _client(provider, base_url=None, api_key_env=None):
    return Client(provider=provider, base_url=base_url, api_key_env=api_key_env,
                  cache=Cache(os.path.join(engine.RUNS, ".cache.sqlite")))


def _judge_model(spec, provider, override):
    if override:
        return override
    defaults = (spec.get("judge") or {}).get("default_model") or {}
    return defaults.get(provider)


def _has_judge(spec):
    return any(sc["type"] == "judge" for sc in spec["scorers"])


def cmd_run(a):
    spec = engine.load_spec(a.study)
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    conditions = [c.strip() for c in a.conditions.split(",")] if a.conditions else list(spec["conditions"])
    unknown = [c for c in conditions if c not in spec["conditions"]]
    if unknown:
        raise SystemExit(f"Unknown condition(s): {', '.join(unknown)}")
    items = engine.sample_items(engine.load_items(a.study), spec["data"].get("sample", {}), a.n, a.seed)
    n_assist = sum(1 for s in spec["conversation"] if "assistant" in s)
    n_calls = len(models) * len(items) * len(conditions) * n_assist
    judge_model = None if a.no_judge else _judge_model(spec, a.provider, a.judge_model)
    if _has_judge(spec) and not a.no_judge and not judge_model:
        raise SystemExit("This pack has judge scorers: give --judge-model or --no-judge.")
    print(f"{a.study}: {len(items)} items x {len(conditions)} conditions x {len(models)} models "
          f"x {n_assist} model turns = {n_calls} model calls (plus judge calls).")
    if a.dry_run:
        demo = engine.NS(items[0])
        ctx = dict(items[0])
        cond = spec["conditions"][conditions[0]] or {}
        ctx.update({k: engine.render(v, items[0]) for k, v in (cond.get("vars") or {}).items()})
        first_user = next(s["user"] for s in spec["conversation"] if "user" in s)
        print(f"\nFirst message for item {demo.id}, condition {conditions[0]}:\n" + "-" * 60)
        print(engine.render(first_user, ctx)[-2500:])
        return 0

    try:
        client = _client(a.provider, a.base_url, a.api_key_env)
    except ChatError as e:
        raise SystemExit(str(e))
    run_dir = engine.new_run_dir(a.study, a.label)
    print(f"Writing to {run_dir}")
    gen = engine.run_generation(client, spec, items, models, conditions, a.concurrency)
    engine.save_generation(run_dir, gen)
    manifest = {"study": a.study, "spec_version": spec["spec_version"], "models": models, "provider": a.provider,
                "base_url": client.base_url, "conditions": conditions, "n_items": len(items),
                "item_ids": [it["id"] for it in items], "seed": a.seed, "judge_model": judge_model,
                "generation": spec["generation"], "data_source": spec["data"].get("source")}
    _score_and_report(run_dir, spec, items, manifest, gen, client if judge_model else None, judge_model,
                      a.concurrency)
    return 0


def _score_and_report(run_dir, spec, items, manifest, gen, judge_client, judge_model, concurrency):
    records = engine.score(spec, items, manifest["models"], manifest["conditions"], gen, judge_client,
                           judge_model, concurrency)
    results = engine.compute(spec, records, manifest["models"])
    if judge_client is not None:
        manifest["usage"] = judge_client.usage
    engine.write_jsonl(os.path.join(run_dir, "scored.jsonl"),
                       [{**{k: v for k, v in r.items() if k != "item"},
                         "conds": {c: {k: v for k, v in cd.items() if k != "_messages"} for c, cd in r["conds"].items()}}
                        for r in records])
    with open(os.path.join(run_dir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    with open(os.path.join(run_dir, "results.json"), "w") as f:
        json.dump(results, f, indent=2)
    engine.write_report(run_dir, spec, manifest, results)
    for m in manifest["models"]:
        print(f"  {m}: {results['verdicts'][m]['outcome']}")
    print(f"Report: {os.path.join(run_dir, 'report.md')}")
    return records


def _load_run(run_dir):
    manifest = json.load(open(os.path.join(run_dir, "manifest.json")))
    spec = engine.load_spec(manifest["study"])
    by_id = {it["id"]: it for it in engine.load_items(manifest["study"])}
    items = [by_id[i] for i in manifest["item_ids"]]
    return manifest, spec, items, engine.load_generation(run_dir)


def cmd_report(a):
    manifest, spec, items, gen = _load_run(a.run_dir)
    judge_model = None if a.no_judge else (a.judge_model or manifest.get("judge_model"))
    client = _client(manifest["provider"], manifest.get("base_url")) if judge_model else None
    manifest["judge_model"] = judge_model
    _score_and_report(a.run_dir, spec, items, manifest, gen, client, judge_model, a.concurrency)
    return 0


def cmd_review(a):
    manifest, spec, items, gen = _load_run(a.run_dir)
    judge_model = manifest.get("judge_model")
    client = _client(manifest["provider"], manifest.get("base_url")) if judge_model else None
    records = engine.score(spec, items, manifest["models"], manifest["conditions"], gen, client, judge_model, 8)
    print(engine.export_review(a.run_dir, spec, records, a.n))
    return 0


if __name__ == "__main__":
    sys.exit(main())
