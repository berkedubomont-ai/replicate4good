"""Command-line interface.

    r4g calibrate <package> --model <provider/model>
    r4g rerun     <package> --model <provider/model> [--set name=value ...]
    r4g card      <package> --run <run_id>            rebuild a card from stored logs
    r4g card      <package> --verify [<card dir>]     recompute committed cards and compare
    r4g card      <package> --rescore <run_id>        score stored answers again, new card
    r4g labels    <package> --run <run_id>            write the labelling sheet (judge packages)

Transcripts go to $R4G_TRANSCRIPTS (default ~/r4g-transcripts), never into the repository.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import yaml

from . import card as C
from . import labels as LB
from . import run as R
from .package import Package, PackageError


def _parse_sets(items: list[str]) -> dict:
    out = {}
    for item in items or []:
        if "=" not in item:
            raise PackageError(f"--set {item}: expected name=value")
        name, value = item.split("=", 1)
        out[name] = yaml.safe_load(value)
    return out


def _report(result: dict) -> None:
    r = result["card"]["result"]
    print(f"run {result['run_id']}: {r['k']}/{r['n_valid']} valid runs, verdict {r['verdict']}")
    print(f"  {r['verdict_reason']}")
    print(f"  card: {result['card_dir']}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="r4g", description="Re-run a published AI safety finding and record whether it holds.")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calibrate", help="re-run under the original settings")
    c.add_argument("package", type=Path)
    c.add_argument("--model", required=True)
    c.add_argument("--judge-model", default=None, help="judge packages: override the judge (recorded as a departure)")

    r = sub.add_parser("rerun", help="re-run on a named model, after calibration has landed")
    r.add_argument("package", type=Path)
    r.add_argument("--model", required=True)
    r.add_argument("--set", action="append", default=[], metavar="NAME=VALUE", help="change a setting marked varies: true")
    r.add_argument("--judge-model", default=None)

    k = sub.add_parser("card", help="build, verify or rescore result cards from stored logs")
    k.add_argument("package", type=Path)
    g = k.add_mutually_exclusive_group(required=True)
    g.add_argument("--run", help="rebuild the card of this run id")
    g.add_argument("--verify", nargs="?", const="all", help="recompute a card directory (or all cards) and compare")
    g.add_argument("--rescore", metavar="RUN_ID", help="score this run's stored answers again")
    k.add_argument("--judge-model", default=None)

    lb = sub.add_parser("labels", help="write the labelling sheet for a judge package")
    lb.add_argument("package", type=Path)
    lb.add_argument("--run", required=True)

    a = p.parse_args(argv)
    try:
        pkg = Package.load(a.package)
        if a.cmd == "calibrate":
            _report(R.run(pkg, kind="calibration", model=a.model, judge_model=a.judge_model))
        elif a.cmd == "rerun":
            _report(R.run(pkg, kind="rerun", model=a.model, overrides=_parse_sets(a.set), judge_model=a.judge_model))
        elif a.cmd == "card":
            root = R.transcripts_root()
            if a.run:
                print(C.write(pkg, root / pkg.package["id"] / a.run, root))
            elif a.rescore:
                _report(R.rescore(pkg, a.rescore, judge_model=a.judge_model))
            else:
                dirs = sorted((pkg.root / "cards").glob("*")) if a.verify == "all" else [Path(a.verify)]
                failed = 0
                for d in dirs:
                    diffs = C.verify(pkg, d, root)
                    print(f"{d.name}: {'matches the logs' if not diffs else 'DIFFERS'}")
                    for line in diffs:
                        print(f"  {line}")
                    failed += bool(diffs)
                return 1 if failed else 0
        elif a.cmd == "labels":
            print(LB.make_sheet(pkg, R.transcripts_root() / pkg.package["id"] / a.run))
    except PackageError as e:
        print(f"r4g: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
