import logging
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

from rich.align import Align
from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from aptivi.automation.ai.agents.usage import TokenUsage
from aptivi.automation.apply.execution.watchdog import elapsed_clock

logger = logging.getLogger(__name__)

@dataclass
class WorkerState:
    """Tracks the current state of the apply worker."""

    worker_id: int = 0
    status: str = "starting"  # starting, applying, applied, failed, expired, captcha, idle, done
    job_title: str = ""
    company: str = ""
    score: int = 0

    start_time: float = 0.0
    actions: int = 0
    last_action: str = ""
    jobs_applied: int = 0
    jobs_failed: int = 0

    jobs_done: int = 0
    total_cost: float = 0.0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0

    usage_reports: int = 0
    log_file: Path | None = None
    application_results: dict[str, str] = field(default_factory=dict)

MAX_EVENTS = 8

_STATUS_STYLES: dict[str, str] = {
    "starting": "dim",
    "idle": "dim",
    "applying": "yellow",
    "applied": "bold green",
    "failed": "red",
    "expired": "dim red",
    "human_required": "yellow",
    "captcha": "magenta",
    "login_issue": "red",
    "done": "bold",
    "needs_review": "magenta",
    "excluded": "dim",
}


class ApplicationDashboard:
    """Mutable presentation state for one application run."""

    def __init__(self, model: str = ""):
        self._started_at = datetime.now().astimezone()
        self._started_clock = elapsed_clock()
        self._worker_states: dict[int, WorkerState] = {}
        self._application_results: dict[str, str] = {}
        self._events: list[str] = []

        self._model = model
        self._lock = threading.Lock()

    def init_worker(self, worker_id: int = 0) -> None:
        """Register the worker in the dashboard state."""
        with self._lock:
            self._worker_states[worker_id] = WorkerState(worker_id=worker_id)

    def update_state(self, worker_id: int = 0, **kwargs) -> None:
        """Update the worker's state fields.

        Args:
            worker_id: Which worker to update.
            **kwargs: Field names and values to set on WorkerState.
        """
        with self._lock:
            state = self._worker_states.get(worker_id)

            if state is not None:
                for key, value in kwargs.items():
                    setattr(state, key, value)

    def get_state(self, worker_id: int = 0) -> WorkerState | None:
        """Read the worker's current state."""
        with self._lock:
            return self._worker_states.get(worker_id)

    def add_event(self, msg: str) -> None:
        """Add a timestamped event to the scrolling event log.

        Args:
            msg: Rich markup string describing the event.
        """
        ts = datetime.now().strftime("%H:%M:%S")
        with self._lock:
            self._events.append(f"[dim]{ts}[/dim] {msg}")

            if len(self._events) > MAX_EVENTS:
                self._events.pop(0)

    def record_application_result(
        self,
        worker_id: int,
        url: str,
        *,
        status: str,
    ) -> None:
        with self._lock:
            results = self._worker_states[worker_id].application_results

            if results.get(url) != "applied":
                results[url] = status

            if self._application_results.get(url) != "applied":
                self._application_results[url] = status

    def record_usage(
        self,
        worker_id: int,
        usage: TokenUsage,
        cost: float = 0.0,
    ) -> None:
        with self._lock:
            state = self._worker_states.get(worker_id)

            if state is not None:
                state.input_tokens += usage.input_tokens
                state.cached_input_tokens += usage.cached_input_tokens
                state.output_tokens += usage.output_tokens
                state.usage_reports += 1
                state.total_cost += cost

    def reset_dashboard(self, model: str = "") -> None:
        """Clear presentation state without restarting the run clock."""
        with self._lock:
            self._model = model
            self._worker_states.clear()
            self._application_results.clear()
            self._events.clear()

    def _render_timing(self) -> Text:
        elapsed = max(
            0,
            int(
                elapsed_clock() - self._started_clock,
            ),
        )
        days, remainder = divmod(elapsed, 86400)
        hours, remainder = divmod(remainder, 3600)
        minutes, seconds = divmod(remainder, 60)
        duration = f"{hours:02d}h {minutes:02d}m {seconds:02d}s"

        if days:
            duration = f"{days}d {duration}"

        started = self._started_at.strftime("%Y-%m-%d %H:%M:%S")

        return Text(
            f"Started: {started}\n"
            f"Elapsed: {duration}",
            style="dim",
        )

    def render_dashboard(self, *, dry_run: bool = False) -> Table:
        table = Table(
            expand=True,
            show_lines=False,
        )
        table.add_column("W", style="bold", width=3, justify="center")
        table.add_column(
            "Job",
            min_width=30,
            max_width=50,
            no_wrap=True,
        )
        table.add_column("Status", width=10, justify="center")
        table.add_column("Time", width=6, justify="right")

        table.add_column(
            "Last Action",
            min_width=20,
            max_width=50,
            overflow="fold",
        )
        table.add_column("Processed", width=9, justify="right")
        table.add_column(
            "OK",
            width=4,
            justify="right",
            style="green",
        )

        table.add_column(
            "Fail Att.",
            width=9,
            justify="right",
            style="red",
        )

        with self._lock:
            states = [
                replace(
                    s,
                    application_results=s.application_results.copy(),
                )
                for s in sorted(
                    self._worker_states.values(),
                    key=lambda s: s.worker_id,
                )
            ]
            application_results = self._application_results.copy()

        total_failed = 0

        for s in states:
            elapsed = ""

            if s.start_time and s.status == "applying":
                elapsed = f"{int(time.time() - s.start_time)}s"

            status_text = Text(
                s.status.upper(),
                style=_STATUS_STYLES.get(s.status, ""),
            )

            job_text = (
                f"{s.job_title[:28]} @ {s.company[:16]}"
                if s.job_title
                else ""
            )

            table.add_row(
                str(s.worker_id),
                job_text,
                status_text,
                elapsed,
                Text(s.last_action),
                str(len(s.application_results)),
                str(
                    sum(
                        v == "applied"
                        for v in s.application_results.values()
                    ),
                ),
                str(s.jobs_failed),
            )

            total_failed += s.jobs_failed

        total_apps = len(application_results)
        total_applied = sum(
            v == "applied"
            for v in application_results.values()
        )

        table.add_section()
        table.add_row(
            "",
            "",
            "",
            "",
            "TOTAL",
            str(total_apps),
            str(total_applied),
            str(total_failed),
            style="bold",
        )

        return table

    def render_summary(self, *, dry_run: bool = False) -> Table:
        with self._lock:
            results = self._application_results.copy()

        outcomes = (
            ("applied", "Applied", "sea_green3"),
            ("failed", "Failed", "indian_red"),
            ("excluded", "Excluded", "white"),
            ("needs_review", "Needs Review", "plum2"),
            ("human_required", "Human Required", "tan"),
        )

        total = len(results)
        applied = sum(
            v == "applied"
            for v in results.values()
        )
        excluded = sum(
            v == "excluded"
            for v in results.values()
        )

        eligible = total - excluded
        success_rate = (
            applied / eligible
            if eligible and not dry_run
            else None
        )

        rate = (
            f"{success_rate:.1%}"
            if success_rate is not None
            else "—"
        )

        table = Table(title="Application Summary", expand=False)
        table.add_column("Outcome", min_width=16)
        table.add_column("Count", width=8, justify="right")

        for status, label, style in outcomes:
            count = sum(
                v == status
                for v in results.values()
            )
            table.add_row(
                label,
                str(count),
                style=style,
            )

        if dry_run:
            table.add_row(
                "Dry Run",
                str(
                    sum(
                        v == "dry_run"
                        for v in results.values()
                    ),
                ),
            )

        table.add_section()
        table.add_row(
            "Total",
            str(total),
            style="bold",
        )

        rate_style = (
            "bold white" if success_rate is None
            else "bold sea_green3" if success_rate >= 0.7
            else "bold tan" if success_rate >= 0.4
            else "bold indian_red"
        )

        table.add_row(
            Text("Success Rate", style="bold"),
            Text(rate, style=rate_style),
        )

        return table

    def render_usage(self) -> Table:
        totals = self.get_totals()
        table = Table(
            title="Token Usage",
            expand=False,
            show_header=False,
        )
        table.add_column("Metric", min_width=18)
        table.add_column("Value", min_width=13, justify="right")

        table.add_row(
            "Model",
            Text(self._model or "—"),
        )

        for label, key in (
            ("Input tokens", "input_tokens"),
            ("Cached input", "cached_input_tokens"),
            ("Uncached input", "uncached_input_tokens"),
            ("Output tokens", "output_tokens"),
        ):
            table.add_row(
                label,
                f"{totals[key]:,}" if totals["usage_reports"] else "—",
            )

        rate = (
            f"{totals['cache_hit_rate']:.1%}"
            if totals["input_tokens"]
            else "—"
        )
        table.add_row("Cache hit rate", rate)

        if totals["cost"]:
            table.add_row("Reported cost", f"${totals['cost']:.3f}")

        return table

    def render_full(self, *, dry_run: bool = False) -> Group:
        header = Group(
            Align.center(
                Text("Aptivi Dashboard", style="bold"),
            ),
            Align.left(
                self._render_timing(),
            ),
        )
        table = self.render_dashboard(dry_run=dry_run)

        summary = Table.grid(expand=True, padding=0)
        summary.add_column(ratio=1, vertical="top")
        summary.add_column(ratio=1, vertical="top")
        summary.add_row(
            Align.left(
                self.render_usage(),
            ),
            Align.right(
                self.render_summary(dry_run=dry_run),
            ),
        )

        with self._lock:
            event_lines = list(self._events)

        if event_lines:
            events_panel = Panel(
                Text.from_markup(
                    "\n".join(event_lines),
                ),
                title="Recent Events",
                border_style="dim",
                height=min(
                    MAX_EVENTS + 2,
                    len(event_lines) + 2,
                ),
            )

            return Group(header, table, summary, events_panel)

        return Group(header, table, summary)

    def get_totals(self) -> dict[str, int | float]:
        """Compute aggregate totals across all workers.

        Returns:
            Application totals, reported cost and aggregate token usage.
        """
        with self._lock:
            applied = sum(
                s.jobs_applied
                for s in self._worker_states.values()
            )

            failed = sum(
                s.jobs_failed
                for s in self._worker_states.values()
            )

            cost = sum(
                s.total_cost
                for s in self._worker_states.values()
            )

            reports = sum(
                s.usage_reports
                for s in self._worker_states.values()
            )

            usage = TokenUsage(
                sum(
                    s.input_tokens
                    for s in self._worker_states.values()
                ),
                sum(
                    s.cached_input_tokens
                    for s in self._worker_states.values()
                ),
                sum(
                    s.output_tokens
                    for s in self._worker_states.values()
                ),
            )

        return {
            "applied": applied,
            "failed": failed,
            "cost": cost,
            "usage_reports": reports,
            "input_tokens": usage.input_tokens,
            "cached_input_tokens": usage.cached_input_tokens,
            "uncached_input_tokens": usage.uncached_input_tokens,
            "output_tokens": usage.output_tokens,
            "cache_hit_rate": usage.cache_hit_rate,
        }
