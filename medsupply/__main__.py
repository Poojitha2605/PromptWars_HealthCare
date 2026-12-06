"""Command line entry point: python -m medsupply [--seed N] [--json]"""
from __future__ import annotations

import argparse

from .data import simulate
from .engine import analyze


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Medicine supply intelligence (simulated data)")
    parser.add_argument("--seed", type=int, default=42, help="random seed for simulated data")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)

    report = analyze(simulate(seed=args.seed))
    if args.json:
        print(report.to_json())
        return 0

    print(f"Report date: {report.today}")
    print(f"\nStock alerts ({len(report.alerts)}):")
    for a in report.alerts[:10]:
        print(f"  [{a.severity}] {a.facility_name}: {a.medicine}, {a.days_cover:g} days of cover")
    print(f"\nProposed transfers ({len(report.transfers)}, all pending approval):")
    for t in report.transfers[:10]:
        print(f"  {t.id}: {t.qty} x {t.medicine} {t.from_facility} -> {t.to_facility} ({t.transit_days} day transit)")
    print(f"\nExpiry risks ({len(report.expiry)}):")
    for e in report.expiry[:10]:
        print(f"  {e['facility']} {e['medicine']}: {e['projected_waste']} units at risk, expires {e['expiry']}")
    print(f"\nProcurement recommendations ({len(report.orders)}):")
    for o in report.orders[:10]:
        print(f"  [{o.urgency}] {o.facility} {o.medicine}: order {o.qty}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
