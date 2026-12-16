"""Token meter, cost and usage history. History keeps totals only, never text."""

import json
import time
from datetime import date, datetime
from pathlib import Path

import litellm

HISTORY = Path.home() / ".windowseat" / "usage.jsonl"


class LimitReached(Exception):
    """The job hit its token limit. Ask the user before going on."""


def estimate(model: str, messages: list, tools: list | None = None) -> int:
    try:
        return litellm.token_counter(model=model, messages=messages, tools=tools)
    except Exception:
        # Unknown tokenizer: rough count, about four characters a token.
        return max(1, len(json.dumps(messages, default=str)) // 4 + len(json.dumps(tools or [])) // 4)


def money(cost: float) -> str:
    return f"${cost:.2f}" if cost >= 1 else f"${cost:.4f}".rstrip("0")


class Meter:
    """Token count for one job. on_change(meter) redraws the floating bar."""

    def __init__(self, stop_at: int | None = None, on_change=lambda meter: None):
        self.stop_at, self.on_change = stop_at, on_change
        self.input = self.output = self.cached = 0  # finished steps
        self.live_input = self.live_output = 0      # current step, estimated
        self.cost, self.cost_known = 0.0, True
        self.note = None        # "uses your plan" / "free, local": replaces the price
        self.estimated = False  # True if a platform sent no usage numbers
        self.steps = 0
        self.model = self.account = None
        self._chars = 0

    @property
    def total(self) -> int:
        return self.input + self.output + self.live_input + self.live_output

    def talking(self, base: int, words: str) -> None:
        """Call on each partial transcript. base = estimate() of everything else."""
        self.live_input = base + max(1, len(words) // 4)
        self.on_change(self)

    def start(self, model: str, messages: list, tools: list | None) -> None:
        self.model = model
        self.live_input, self.live_output, self._chars = estimate(model, messages, tools), 0, 0
        self.on_change(self)
        if self.stop_at and self.total > self.stop_at:
            self.live_input = 0
            self.on_change(self)
            raise LimitReached(f"This job would pass {self.stop_at:,} tokens.")

    def chunk(self, chunk) -> None:
        for choice in chunk.choices:
            self._chars += len(choice.delta.content or "")
            for call in choice.delta.tool_calls or []:
                self._chars += len(call.function.arguments or "")
        self.live_output = self._chars // 4
        self.on_change(self)

    def finish(self, model: str, reply, reported: bool = True) -> None:
        """Replace the estimate with the reported numbers."""
        self.steps += 1
        self.estimated = self.estimated or not reported
        self.input += reply.usage.prompt_tokens
        self.output += reply.usage.completion_tokens
        details = getattr(reply.usage, "prompt_tokens_details", None)
        self.cached += getattr(details, "cached_tokens", None) or 0
        if not self.note:
            try:
                cost = litellm.completion_cost(completion_response=reply, model=model)
            except Exception:
                cost = None
            # A $0 price for a paid call means "not in the price list", never show it as free.
            if not cost and (reply.usage.prompt_tokens or reply.usage.completion_tokens):
                self.cost_known = False
            else:
                self.cost += cost or 0.0
        self.live_input = self.live_output = 0
        self.on_change(self)

    def failed(self) -> None:
        """Keep the estimate if output had started, since it may be billed."""
        if self.live_output:
            self.input += self.live_input
            self.output += self.live_output
            self.estimated = True
            self.cost_known = self.cost_known and bool(self.note)
        self.live_input = self.live_output = 0
        self.on_change(self)

    def price(self) -> str:
        if self.note:
            return self.note
        return money(self.cost) if self.cost_known else "price unknown"

    def line(self) -> str:
        """`4,305 in · 102 out · $0.005`, with ~ while anything is an estimate."""
        live = bool(self.live_input or self.live_output)
        mark = "~" if live or self.estimated else ""
        tokens_in = self.input + self.live_input
        tokens_out = self.output + self.live_output
        text = f"{mark}{tokens_in:,} in · {mark}{tokens_out:,} out"
        if live:
            return text
        if self.cached:
            text += f" ({self.cached:,} cached)"
        return f"{text} · {self.price()}"


def record(meter: Meter, account: str, model: str, file: Path = HISTORY) -> None:
    """Append one line of totals: time, account, model, tokens, cost. Never the text."""
    file.parent.mkdir(parents=True, exist_ok=True)
    row = {"time": datetime.now().isoformat(timespec="seconds"), "account": account, "model": model,
           "input": meter.input, "output": meter.output, "cached": meter.cached,
           "cost": round(meter.cost, 6) if meter.cost_known and not meter.note else None,
           "note": meter.note}
    with file.open("a", encoding="utf-8") as out:
        out.write(json.dumps(row) + "\n")


def today(file: Path = HISTORY, day: date | None = None) -> dict:
    """Totals for one day: tokens, known cost, and whether some cost is unknown."""
    day = (day or date.today()).isoformat()
    totals = {"input": 0, "output": 0, "cost": 0.0, "unknown": False, "by": {}}
    if not file.exists():
        return totals
    for raw in file.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        if not str(row.get("time", "")).startswith(day):
            continue
        totals["input"] += row.get("input", 0)
        totals["output"] += row.get("output", 0)
        if row.get("cost") is not None:
            totals["cost"] += row["cost"]
        elif not row.get("note"):
            totals["unknown"] = True
        key = f"{row.get('account')}:{row.get('model')}"
        by = totals["by"].setdefault(key, {"input": 0, "output": 0, "calls": 0})
        by["input"] += row.get("input", 0)
        by["output"] += row.get("output", 0)
        by["calls"] += 1
    return totals


class Throttle:
    """Call fn at most `per_second` times a second (the meter redraws five times a second)."""

    def __init__(self, fn, per_second: float = 5):
        self.fn, self.gap, self.last = fn, 1 / per_second, 0.0

    def __call__(self, meter: Meter) -> None:
        now = time.monotonic()
        if now - self.last >= self.gap:
            self.last = now
            self.fn(meter)


STEPS = Path.home() / ".windowseat" / "steps.jsonl"


def speed(file: Path = STEPS) -> list[dict]:
    """Time per model call, per account:model: median seconds, calls, success rate."""
    import statistics
    rows: dict[str, list[dict]] = {}
    if not file.exists():
        return []
    for raw in file.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(raw)
        except ValueError:
            continue
        rows.setdefault(f"{row.get('account')}:{row.get('model')}", []).append(row)
    out = []
    for key, items in rows.items():
        seconds = [r["seconds"] for r in items if r.get("ok")]
        out.append({"entry": key, "calls": len(items), "median": statistics.median(seconds) if seconds else None,
                    "success": sum(1 for r in items if r.get("ok")) / len(items)})
    return sorted(out, key=lambda r: (r["median"] is None, r["median"] or 0))


def best(rows: list[dict], min_calls: int = 10, min_success: float = 0.9) -> str | None:
    good = [r for r in rows if r["median"] is not None and r["calls"] >= min_calls and r["success"] >= min_success]
    return good[0]["entry"] if good else None
