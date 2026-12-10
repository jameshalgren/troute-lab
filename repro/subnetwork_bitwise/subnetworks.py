"""Where are the subnetwork boundaries at each subnetwork_target_size?

AI-written (Claude, 2026-12-09); not yet reviewed.

Runs T-Route for one hour in by-subnetwork-jit mode at each target size, with
`troute.nhd_network.build_subnetworks` (the function both by-subnetwork modes call)
wrapped so that its arguments (T-Route's own connections) and result are recorded.
Writes results/subnetworks.json: per target size, the number of subnetworks and orders,
the "connecting nodes" (a subnetwork's upstream segments that are computed in another
subnetwork and passed in as off-network upstream results) and the segments immediately
downstream of them, with their number of upstream segments. analyze.py uses it to ask
whether runs first diverge there.

Must run with the Python of a T-Route build.

    python subnetworks.py potomac_storm 100000 10000 2000 500 100
"""
from __future__ import annotations

import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from run_mode import config  # noqa: E402


def main() -> int:
    case, targets = sys.argv[1], [int(t) for t in sys.argv[2:]]
    import nwm_routing.__main__ as M
    from troute import nhd_network as N

    original = N.build_subnetworks
    seen: dict = {}

    def recording(connections, rconn, min_size, sources=None):
        res = original(connections, rconn, min_size, sources)
        seen.update(connections=connections, rconn=rconn, master=res)
        return res

    N.build_subnetworks = recording
    M.nwm_output_generator = lambda *a, **k: None
    out = {"case": case, "targets": {}}
    for t in targets:
        seen.clear()
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "c.yaml"
            cfg.write_text(yaml.safe_dump(config(case, 300, True, 1, "by-subnetwork-jit", t, 1)))
            M.main_v04(["-f", str(cfg)])
        conn, rconn, master = seen["connections"], seen["rconn"], seen["master"]
        if "junctions_by_n_upstream" not in out:
            n_up = Counter(len(rconn.get(s, ())) for s in conn)
            out["n_segments"] = len(conn)
            out["junctions_by_n_upstream"] = {str(k): v for k, v in sorted(n_up.items()) if k > 1}
        n_sub, orders, cn = 0, 0, set()
        for net in master.values():
            orders = max(orders, len(net))
            for subs in net.values():
                n_sub += len(subs)
                for s in subs.values():
                    cn |= {int(x) for x in s["connecting_nodes"]}
        below = sorted({int(conn[c][0]) for c in cn if conn.get(c)})
        out["targets"][str(t)] = {
            "n_subnetworks": n_sub, "n_orders": orders, "n_independent_networks": len(master),
            "connecting_nodes": sorted(cn),
            "downstream_of_connecting": below,
            "downstream_n_upstream": dict(Counter(str(len(rconn.get(b, ()))) for b in below)),
        }
        print(f"ok      target {t}: {n_sub} subnetworks in {orders} orders, "
              f"{len(cn)} connecting nodes", flush=True)
    (HERE / "results").mkdir(exist_ok=True)
    (HERE / "results" / "subnetworks.json").write_text(json.dumps(out) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
