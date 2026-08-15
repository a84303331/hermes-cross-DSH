"""DSH client layer for the HCD (hermes-cross-DSH) bridge.

Owns the DeepSeek Harness SDK runtime subprocess and the contextId<->sessionId
mapping that turns A2A conversation contexts into durable DSH sessions.

A2A context  -> DSH session  (multi-turn: same context reuses the same session)
DSH session  -> persisted under session_root (JSONL), so the mapping plus the
session logs survive bridge restarts.

The A2A server layer (Hermes-owned) calls prompt_context() per inbound
SendMessage and wraps the returned PromptOutcome into an A2A task result.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path

from deepseek_harness import DeepSeekHarness, DeepSeekHarnessConfig, RunResult


class DshRuntimeError(RuntimeError):
    """A prompt could not be delivered to the DSH runtime."""


@dataclass(slots=True)
class PromptOutcome:
    session_id: str
    final_response: str
    finish_reason: str | None
    events: list[dict]


class ContextMap:
    """contextId <-> sessionId mapping with atomic JSON persistence."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if self.path.exists():
            self._data = json.loads(self.path.read_text(encoding="utf-8"))

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            tmp.replace(self.path)

    def get(self, context_id: str) -> str | None:
        return self._data.get(context_id)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
        self.save()

    def bind(self, context_id: str, session_id: str) -> None:
        with self._lock:
            self._data[context_id] = session_id
        self.save()

    def all(self) -> dict[str, str]:
        with self._lock:
            return dict(self._data)


class DshClient:
    """Owns one DSH runtime subprocess and answers prompts on mapped sessions."""

    def __init__(
        self,
        *,
        provider: str = "deepseek-official",
        model: str = "deepseek-v4-flash",
        max_tokens: int | None = None,
        session_root: str | Path | None = None,
        mapping_path: str | Path | None = None,
        request_timeout_seconds: float | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.max_tokens = max_tokens
        self.session_root = Path(session_root).resolve() if session_root else None
        self.request_timeout_seconds = request_timeout_seconds
        base = Path(mapping_path).resolve() if mapping_path else (self.session_root or Path.cwd())
        self.mapping = ContextMap(base / "context-map.json")
        self._harness: DeepSeekHarness | None = None
        self._lock = threading.Lock()
        # Runtime generation. DSH cannot resume persisted sessions after a
        # restart (persisted-log vs live-session id-collision guard), so each
        # new runtime generation drops stale mappings and fresh contexts get
        # fresh session ids instead of colliding with dead ones.
        self._generation = 0

    # -- runtime lifecycle ---------------------------------------------------

    @property
    def running(self) -> bool:
        return self._harness is not None

    def start(self) -> None:
        with self._lock:
            if self._harness is not None:
                return
            self._generation += 1
            self.mapping.clear()
            cfg = DeepSeekHarnessConfig(
                provider=self.provider,
                model=self.model,
                max_tokens=self.max_tokens,
                session_root=str(self.session_root) if self.session_root else None,
                request_timeout_seconds=self.request_timeout_seconds,
            )
            harness = DeepSeekHarness(cfg)
            harness.start()
            self._harness = harness

    def close(self) -> None:
        with self._lock:
            if self._harness is not None:
                self._harness.close()
                self._harness = None

    # -- prompt plumbing ------------------------------------------------------

    def prompt_context(self, context_id: str, text: str) -> PromptOutcome:
        """One user turn in an A2A context; maps/reuses the DSH session."""
        session_id = self.mapping.get(context_id)
        if session_id is None:
            session_id = f"hcd-g{self._generation}-{context_id[:12]}"
            self.mapping.bind(context_id, session_id)
        return self.prompt_session(session_id, text)

    def prompt_session(self, session_id: str, text: str) -> PromptOutcome:
        self.start()
        harness = self._harness
        if harness is None:
            raise DshRuntimeError("runtime not started")
        try:
            result: RunResult = harness.start_session(session_id).run(text)
        except Exception as exc:
            self._restart()
            raise DshRuntimeError(f"prompt failed: {exc}") from exc
        return PromptOutcome(
            session_id=result.session_id,
            final_response=result.final_response,
            finish_reason=result.finish_reason,
            events=[e for e in result.events if isinstance(e, dict)],
        )

    def _restart(self) -> None:
        """Drop a dead runtime so the next prompt starts a fresh one."""
        try:
            self.close()
        except Exception:
            pass
        self._harness = None

    # -- introspection ---------------------------------------------------------

    def context_map(self) -> dict[str, str]:
        return self.mapping.all()
