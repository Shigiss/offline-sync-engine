# Offline sync engine

**A repair was uploaded at 14:00. The dispatcher put it on hold at 10:05. Was the technician already done?**

The tablet says 10:04, but its clock can drift by two minutes. That puts the finish anywhere between 10:02 and 10:06. Both sequences are possible. This Python example sends the case to a person and retains the evidence in SQLite.

[Try the interactive clock simulation](https://xfiction-lab.shigis.chatgpt.site/#reports) · [Decision logic](reconcile.py) · [SQLite inbox](inbox.py) · [Tests](tests/test_sync.py)

![Flow · Receive a finish window, deduplicate reports and compare the hold](media/flow.svg)

## Run locally

Use Python 3.11+ with the standard library. The default demo uses four synthetic repairs in memory and makes no network calls.

```sh
python demo.py
python -m unittest discover -s tests -v
```

To simulate a restart, run `python demo.py --db repairs.sqlite` twice in the same directory. The second run identifies every original delivery as a retry. The second device’s report on R-04 is already present when the replay begins.

## How the decision works

Each device supplies a stable event ID, a repair ID, a timestamp with a UTC offset and a maximum clock error in seconds. A separate service log supplies one authoritative hold per repair.

```mermaid
flowchart LR
    Device[Offline device] -->|Report and error bound| Store[(SQLite inbox)]
    Log[Service log] -->|Hold time| Store
    Store --> Read[Read one repair snapshot]
    Read -->|Missing evidence| Wait[Wait]
    Read -->|Different reports| Human[Review]
    Read -->|One finish window| Order{Relative to hold}
    Order -->|Entirely before| Accept[Accept]
    Order -->|Touches or overlaps| Human
    Order -->|Entirely after| Flag[Flag conflict]
```

The engine compares the **closed interval** from recorded time minus clock error to recorded time plus clock error against the hold. A tie at either endpoint goes to review. A receipt earlier than even the earliest possible finish also goes to review because the clock bound is inconsistent.

| Synthetic repair | Possible finish in UTC | Hold at 10:05 |
| --- | --- | --- |
| R-01 | 10:01–10:03 | Accept |
| R-02 | 10:02–10:06 | Review |
| R-03 | 10:08–10:10 | Flag conflict |
| R-04 | 10:05 exactly | Review, then flag disagreement when a second device reports a different finish |

## A failure worth testing

A server that orders events by upload time flags R-01 as a conflict. The technician finished at least two minutes before the hold. The [late upload regression test](tests/test_sync.py) verifies that R-01 still passes at 14:00. A separate boundary test checks the exact second where a strict ordering becomes ambiguous.

The harder failure is a reconnect that resends a report after another device has already contradicted it. A last-write-wins policy would hide one account. Here each delivery enters a transaction and each decision reads one snapshot.

| Incoming event | Effect |
| --- | --- |
| Same ID and normalized payload | Return `False` and preserve the original receipt |
| Same ID and different payload, or a changed hold | Raise `Collision` and keep the original evidence |
| Different IDs with matching finish evidence | Keep both and evaluate one window |
| Different IDs with different finish evidence | Route to review regardless of arrival order |
| No report, or consistent reports with no hold | Wait for that input and recompute on the next read |

The concurrency test delivers a single event 16 times across four workers with separate SQLite connections, then reopens the database and retries. Only one delivery should insert a row.

**Two finishes, one wall clock.** When clocks fall back, 03:30 at UTC+03 and 03:30 at UTC+02 are an hour apart. A hold at 01:00 UTC falls between them. The [sync tests](tests/test_sync.py) reject a retry that switches offsets without changing the displayed time. Two distinct reports with these timestamps require review. Conflicting reports also trigger review before a delayed hold arrives.

See [XFiction Agent Lab](https://github.com/Shigiss/xfiction-agent-lab) for a separate implementation that records human decisions without overwriting the original evidence.

## Scope

This is a local reconciliation component. The linked XFiction page is a separate browser simulation of the clock rule. Both use fictional examples.

The component assumes trusted server timestamps, a supplied error bound and one completion per repair. It accepts late evidence, so decisions can change. A deployment would need a finalization policy before triggering irreversible work, plus authentication, clock calibration and a workflow for resolving disagreements. The demo leaves existing records intact and never dispatches work.

[Share image](media/social-preview.png) · [XFiction Agent Lab](https://shigiss.github.io/xfiction-agent-lab/) · [Sigitas Pečiukaitis](https://github.com/Shigiss)
