"""Bounded read-only traceback retrieval, independent of any model or tokenizer."""
import json
import re
from dataclasses import dataclass

FRAME = re.compile(r'^\s*File "([^"]+)", line (\d+), in (\S+)\s*$')
ENDING = re.compile(r'^([a-zA-Z_][\w.]*):(?: |$)')


class TraceReader:
    """Only keep the latest matching frame while waiting for the exception."""

    def __init__(self, trace):
        self.prefix = 'trace=' + trace + ' '
        self.started = False
        self.last = None

    def feed(self, records):
        for n, row in records:
            if not row.startswith(self.prefix):
                continue
            text = row[len(self.prefix):]
            if text.startswith('Traceback (most recent call last):'):
                self.started, self.last = True, None
                continue
            if not self.started:
                continue
            match = FRAME.match(text)
            if match:
                self.last = dict(file=match[1], function=match[3], line=int(match[2]), log_line=n)
                continue
            end = ENDING.match(text)
            if self.last and end:
                return {**self.last, 'exception': end[1]}
        return None


@dataclass(frozen=True)
class Page:
    first: int
    last: int
    matches: int
    payload: str
    answer: object


class PayloadLimit(Exception):
    """Failure is explicit, never infer the answer from an incomplete page."""


def read_pages(rows, event, trace, *, radius=16, reads=4, cap=4096, incremental=True):
    """Read windows on an immutable snapshot. All line numbers are 1-based.

    Both variants double the upper bound. The baseline requests the whole
    prefix each time. The cursor advances even if a page matches zero lines.
    """
    if not 1 <= event <= len(rows) or min(radius, reads, cap) < 1:
        raise ValueError("invalid window")
    reader = TraceReader(trace)
    high = event
    for _ in range(reads):
        if high >= len(rows):
            break
        low = high if incremental else event
        high = min(len(rows), event + radius)
        if not incremental:
            reader = TraceReader(trace)
        records = [(n, rows[n - 1]) for n in range(low + 1, high + 1)
                   if rows[n - 1].startswith(reader.prefix)]
        payload = json.dumps(records, ensure_ascii=False, separators=(',', ':'))
        if len(payload) > cap:
            raise PayloadLimit("return budget exceeded")
        answer = reader.feed(records)
        yield Page(low + 1, high, len(records), payload, answer)
        if answer:
            break
        radius *= 2
