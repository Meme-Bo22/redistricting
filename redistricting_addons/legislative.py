"""State legislative districts: neutral maps and a consensus map for a state senate (pilot, added 2026-12-03).

In short (for people): the same method as the congressional maps, used for a state senate instead. For each pilot
state the computer draws thousands of neutral senate maps (plain, counties whole, ZIP areas, towns, school
districts, rivers & ridges, watersheds), each district within 1% of equal population and in one piece on real Census
borders. Then the STAPLE consensus step merges them into one senate map that they agree on most, with an agreement
score per block group. Five state senates to start: Pennsylvania (50 seats), Michigan (38), Wisconsin (33),
Colorado (35) and North Carolina (50).

For AI agents (detailed):
- ``SENATE``: pilot state -> senate seats (2026). ``job`` mirrors ``batch.job`` for a ``*-census`` scheme but sets
  ``g.k`` to the senate size and drops the congressional plans (solver, official), so ``ensemble.run`` starts both chains from
  ``tree_seed`` plans. Default moves per chain ``max(50000, 2000 x seats)`` (as for congress; the
  chains' agreement is still checked with ``batch.check`` and stored in ``index.json``).
- Output under ``site/data/legislative/senate/``: ``ensembles/<ST><suffix>.json`` (summary, same format as
  ``site/data/ensembles``), ``ensembles/maps/<ST><suffix>.json`` (typical + each chain's final map),
  ``ensembles/index.json``, ``consensus/<ST>.staple.census.json`` (``consensus.consensus`` with ``k``, ``maps``,
  ``out_dir``). Suffixes are ``batch.ALL_VARIANTS`` ones, so file names match the congressional ones.
- ``python -m redistricting_addons.legislative [--states PA MI] [--workers N] [--steps N] [--consensus-only]``.
  Resumable: a scheme whose summary file exists is skipped unless ``--redo``. Below-normal process priority.
- Audit: ``audit_maps.py`` checks these maps against the senate size (``legislative_files``).
- Existing modules are unchanged apart from added optional arguments (``consensus.consensus``/``inputs``).
"""
from __future__ import annotations

import argparse
import json
import time
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np

from .ensemble import ROOT, load_state, run

SENATE = {"PA": 50, "MI": 38, "WI": 33, "CO": 35, "NC": 50}
BASE = ROOT / "site" / "data" / "legislative" / "senate"
ENS = BASE / "ensembles"
MAPS = ENS / "maps"
CONS = BASE / "consensus"
SCHEMES = ["plain-census", "county20-census", "zip20-census", "town20-census", "school20-census",
           "nature20-census", "huc20-census"]


def seats(st):
    return SENATE[st]


def default_steps(k):
    return max(50000, 3000 * k)


def out_name(st, variant):
    from .batch import ALL_VARIANTS
    return f"{st}{ALL_VARIANTS[variant][1]}.json"


def job(st, variant, steps, seed=0, burn=2000, every=10, tol=0.01):
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except Exception:
        pass
    from .batch import ALL_VARIANTS, CENSUS_OF, GEO_VARIANTS, ZIP_VARIANTS, check
    t0 = time.time()
    base = CENSUS_OF.get(variant, variant)
    g = load_state(ROOT / "site" / "data" / f"{st}.json", graph="census")
    g.k = seats(st)
    g.plans = {}  # the congressional plans (solver, official) have the wrong number of districts
    if base in ZIP_VARIANTS:
        z = json.loads((ROOT / "site" / "data" / "sci" / "zcta" / f"{st}.json").read_text(encoding="utf-8"))
        g.zcta = np.asarray(z["bg_zcta"], dtype="int64")
    if base in GEO_VARIANTS:
        from .geo_layers import attach
        attach(g, st, GEO_VARIANTS[base][2])
    res = run(g, g.k, steps, burn, every, tol, ALL_VARIANTS[variant][0], seed, chains=2, log=None, keep_maps=True)
    maps = res.pop("maps")
    res["chamber"], res["districts"] = "senate", g.k
    MAPS.mkdir(parents=True, exist_ok=True)
    (MAPS / out_name(st, variant)).write_text(json.dumps({"abbr": st, "variant": variant, "chamber": "senate",
                                                          "districts": g.k, **maps}, separators=(",", ":")),
                                              encoding="utf-8")
    (ENS / out_name(st, variant)).write_text(json.dumps(res, separators=(",", ":")), encoding="utf-8")
    ok, tv, sh = check(res, 0.10, 0.01)
    return st, variant, {"passed": ok, "seats_tv": tv, "share_diff": sh, "moves_per_chain": steps,
                         "seconds": round(time.time() - t0)}


def cons_job(st):
    try:
        import ctypes
        ctypes.windll.kernel32.SetPriorityClass(ctypes.windll.kernel32.GetCurrentProcess(), 0x4000)
    except Exception:
        pass
    from .consensus import consensus
    return st, consensus(st, k=seats(st), maps=MAPS, out_dir=CONS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m redistricting_addons.legislative", description=__doc__.split("\n\n")[0])
    ap.add_argument("--states", nargs="*", default=list(SENATE), choices=list(SENATE))
    ap.add_argument("--schemes", nargs="*", default=SCHEMES, choices=SCHEMES)
    ap.add_argument("--workers", type=int, default=12)
    ap.add_argument("--steps", type=int, help="moves per chain (default max(50000, 3000 x seats))")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--redo", action="store_true")
    ap.add_argument("--consensus-only", action="store_true")
    # added 2026-12-04: redo only the schemes whose two chains disagreed, with longer chains
    ap.add_argument("--failed", action="store_true", help="redo only schemes that failed the two-chain check")
    ap.add_argument("--longer", type=float, default=1.0, help="multiply the default moves per chain (with --failed)")
    a = ap.parse_args(argv)
    ENS.mkdir(parents=True, exist_ok=True)
    idx_p = ENS / "index.json"
    idx = json.loads(idx_p.read_text(encoding="utf-8")) if idx_p.exists() else {}
    if a.failed:
        bad = [(st, v) for st in a.states for v in a.schemes if not idx.get(st, {}).get(v, {}).get("passed", True)]
        a.states = sorted({st for st, _ in bad}, key=lambda s: a.states.index(s))
        a.schemes = sorted({v for _, v in bad}, key=SCHEMES.index)
        a.redo = True
    if not a.consensus_only:
        todo = [(st, v) for st in a.states for v in a.schemes if a.redo or not (ENS / out_name(st, v)).exists()]
        if a.failed:
            todo = [x for x in todo if x in bad]
        todo.sort(key=lambda x: -seats(x[0]))
        with ProcessPoolExecutor(a.workers) as ex:
            futs = {ex.submit(job, st, v, a.steps or int(default_steps(seats(st)) * a.longer), a.seed): (st, v)
                    for st, v in todo}
            for f in as_completed(futs):
                st, v = futs[f]
                try:
                    _, _, r = f.result()
                except Exception as e:  # noqa: BLE001
                    print(st, v, "error", repr(e), flush=True)
                    continue
                idx.setdefault(st, {})[v] = {"file": out_name(st, v), **r}
                idx_p.write_text(json.dumps(dict(sorted(idx.items())), indent=1), encoding="utf-8")
                print(st, v, json.dumps(r), flush=True)
    with ProcessPoolExecutor(min(a.workers, len(a.states))) as ex:
        for st, r in ex.map(cons_job, a.states):
            print(st, "consensus", json.dumps(r), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
