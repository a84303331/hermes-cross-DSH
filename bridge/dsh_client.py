"""DSH client layer for the HCD (hermes-cross-DSH) bridge.

Owns the DeepSeek Harness SDK runtime subprocess and the contextId<->sessionId
mapping that turns A2A conversation contexts into durable DSH sessions.

A2A context  -> DSH session  (multi-turn: same context reuses the same session)
session     -> persisted under session_root (JSONL) for audit

DSH cannot resume a persisted session after a runtime restart (persisted-log
vs live-session id-collision guard, verified: finish_reason=error). So the
client keeps ONE runtime alive and tracks a persistent *generation*: every
genuine runtime (re)start bumps the generation, drops stale mappings, and new
contexts bind fresh session ids that cannot collide with dead sessions.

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
    """contextId <-> sessionId mapping + persistent generation counter.

    The JSON file stores both the generation (meta key "_generation") and the
    context bindings, so a restarted bridge continues the generation sequence
    and never reuses a session id that a previous runtime persisted.
    """

    _GEN_KEY = "_generation"

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()
        self._data: dict[str, str] = {}
        self.generation: int = 0
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        self.generation = int(raw.get(self._GEN_KEY, 0))
        self._data = {k: v for k, v in raw.items() if k != self._GEN_KEY}

    def save(self) -> None:
        with self._lock:
            raw: dict[str, object] = dict(self._data)
            raw[self._GEN_KEY] = self.generation
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(raw, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            tmp.replace(self.path)

    def get(self, context_id: str) -> str | None:
        return self._data.get(context_id)

    def bind(self, context_id: str, session_id: str) -> None:
        with self._lock:
            self._data[context_id] = session_id
        self.save()

    def bump_generation(self) -> int:
        with self._lock:
            self.generation += 1
            self._data.clear()
        self.save()
        return self.generation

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

    # -- runtime lifecycle ---------------------------------------------------

    @property
    def running(self) -> bool:
        return self._harness is not None

    def start(self) -> None:
        with self._lock:
            if self._harness is not None:
                return
            generation = self.mapping.bump_generation()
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
        """One user turn in an A2A context; maps/reuses the DSH session.

        start() runs first so the generation is settled before a new binding
        is minted; an already-running runtime makes it a no-op.
        """
        self.start()
        session_id = self.mapping.get(context_id)
        if session_id is None:
            session_id = f"hcd-g{self.mapping.generation}-{context_id[:12]}"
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
        """Drop a dead runtime so the next prompt starts a fresh generation."""
        try:
            self.close()
        except Exception:
            pass
        self._harness = None

    # -- introspection ---------------------------------------------------------

    def context_map(self) -> dict[str, str]:
        return self.mapping.all()

    @property
    def generation(self) -> int:
        return self.mapping.generation
