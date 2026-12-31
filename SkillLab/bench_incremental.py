"""Reproduce the bounded-window comparison without model weights or external data."""
import argparse
import json
import traceback
from pathlib import Path

from incremental import PayloadLimit, read_pages

# Factorial fixture grid defined independently of the GEPA selection set.
DISTANCES = (8, 16, 17, 29, 32, 33, 58, 64, 65, 103, 126, 128)
STRIDES = (2, 5, 11)
EVENT = 101
TRACE = "ci-408"
BUDGET = dict(radius=16, reads=4, cap=4096)


def parse_field(data):
    return {"seq": int(data["seq"])}


def fixture(distance, stride):
    """Capture a real exception and interleave independent background events."""
    invalid = {2: {}, 5: dict(seq="n/a"), 11: dict(seq=None)}
    try:
        parse_field(invalid[stride])
    except (TypeError, ValueError, KeyError) as exc:
        leaf = traceback.extract_tb(exc.__traceback__)[-1]
        name = Path(leaf.filename).name
        kind = type(exc).__name__
        frame = f'  File "{name}", line {leaf.lineno}, in {leaf.name}'
        expected = dict(file=name, function=leaf.name, line=leaf.lineno, exception=kind)
    else:
        raise AssertionError("fixture did not throw")
    # Start, stack frame and exception can fall in different windows.
    rows = [f'trace=other worker waiting step={i}' for i in range(400)]
    rows[EVENT - 1] = f'ERROR trace={TRACE} code=FIELD'
    def put(offset, text):
        rows[EVENT - 1 + offset] = f'trace={TRACE} '+text
    for i in range(stride, distance, stride):
        put(i, f'  progress {i}')
    put(1, "Traceback (most recent call last):")
    put(2, '  File "main.py", line 42, in run')
    position = distance // 2
    put(position, frame)
    put(distance, kind + ': invalid field')
    expected["log_line"] = EVENT + position
    return tuple(rows), expected


def compare():
    details = []
    for distance in DISTANCES:
        for stride in STRIDES:
            rows, expected = fixture(distance, stride)
            item = dict(offset=distance, stride=stride)
            for label in ("prefix", "cursor"):
                pages = list(read_pages(rows, EVENT, TRACE, incremental=label == "cursor", **BUDGET))
                coverage = [n for p in pages for n in range(p.first, p.last + 1)]
                item[label] = dict(
                    correct=int(pages[-1].answer == expected),
                    calls=len(pages),
                    scanned=len(coverage),
                    repeated=len(coverage) - len(set(coverage)),
                    json_chars=sum(len(p.payload) for p in pages),
                )
            assert item["cursor"]["calls"] == item["prefix"]["calls"]
            assert item["cursor"]["repeated"] == 0
            details.append(item)
    totals = {}
    for label in ("prefix","cursor"):
        totals[label] = {k:sum(item[label][k] for item in details) for k in details[0][label]}
        assert totals[label]["correct"] == len(details)
    savings = {k:round(100*(1-totals['cursor'][k]/totals['prefix'][k]), 1)
               for k in ("scanned","json_chars")}
    return dict(scope="Paired synthetic logs, measured after the event is indexed. Only range scans and returned JSON are counted.",
                cases=len(details), config=BUDGET, totals=totals, reduction_percent=savings,
                controls=check_controls(), cases_by_condition=details)


def check_controls():
    """Separate controls for failure modes and all-empty pages."""
    checks=[]
    def scan(rows, **options):
        return list(read_pages(rows, EVENT, TRACE, **{**BUDGET, **options}))
    rows, expected = fixture(65, 2)
    assert not scan(rows[:EVENT + 64])[-1].answer
    checks.append("truncated traceback")
    assert not scan(rows, reads=3)[-1].answer
    checks.append("out of reads")
    for stride in STRIDES:
        beyond, _ = fixture(129, stride)
        assert not scan(beyond)[-1].answer
    checks.append("ending outside 128-line budget")
    changed = list(rows)
    changed[EVENT + 64] = 'trace=other KeyError: unrelated'
    assert not scan(changed)[-1].answer
    checks.append("foreign exception")
    try:
        scan(rows, cap=12)
    except PayloadLimit:
        checks.append("overlarge payload")
    else:
        raise AssertionError("budget bypassed")
    assert not scan(rows[:EVENT])
    checks.append("empty tail")
    late = rows[:EVENT] + ('trace=other ping',)*48 + rows[EVENT:]
    pages = scan(late)
    assert not pages[0].matches and not pages[1].matches
    assert pages[-1].answer == {**expected, "log_line": expected["log_line"] + 48}
    checks.append("empty windows before traceback")
    return checks


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--save", action="store_true", help="refresh results/incremental.json")
    args = cli.parse_args()
    if not __debug__:
        raise RuntimeError("run without -O to keep assertions enabled")
    report = compare()
    if args.save:
        target = Path(__file__).parent / "results" / "incremental.json"
        target.parent.mkdir(exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf8")
    print(json.dumps({k:v for k,v in report.items() if k != "cases_by_condition"}, indent=2))
