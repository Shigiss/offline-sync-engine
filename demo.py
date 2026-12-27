"""Run four synthetic repairs and redeliver the same messages after a reconnect."""

import argparse
from datetime import datetime, timedelta, timezone

from inbox import open_inbox
from reconcile import Finish


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=":memory:", help="Optional SQLite path for persistent replays")
    args = parser.parse_args()
    start = datetime(2026, 1, 15, 10, tzinfo=timezone.utc)
    hold = start + timedelta(minutes=5)
    receipt = start + timedelta(hours=4)
    print("Hold 10:05 UTC   |   Upload 14:00 UTC   |   Synthetic repairs")
    print("Repair  Possible finish      Delivery   Decision")
    with open_inbox(args.db) as inbox:
        for repair, minute, error in [
            ("R-01", 2, 60), ("R-02", 4, 120), ("R-03", 9, 60), ("R-04", 5, 0)
        ]:
            finish = Finish(start + timedelta(minutes=minute), error)
            early, late = finish.window()
            event = f"tablet/{repair}"
            inserted = inbox.report(event, repair, finish, receipt)
            inbox.hold(repair, hold)
            delivery = "new" if inserted else "retry"
            print(f"{repair}    {early:%H:%M} to {late:%H:%M}       {delivery:<10} {inbox.decide(repair).value}")
            inbox.report(event, repair, finish, receipt + timedelta(hours=1))
        other = Finish(start + timedelta(minutes=7), 30)
        inbox.report("phone/R-04", "R-04", other, receipt + timedelta(hours=2))
        print(f"R-04    Second device arrives           {inbox.decide('R-04').value}")


if __name__ == "__main__":
    main()
