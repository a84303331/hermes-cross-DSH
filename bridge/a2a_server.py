"""A2A server layer for the HCD (hermes-cross-DSH) bridge — Hermes-owned.

標準 A2A server：對外 JSON-RPC over HTTP（:9902），收到 SendMessage 後呼叫
DshClient.prompt_context()，把 DSH 回覆包成 A2A task result。對接 Hermes 的
a2a_call（方向一）。

依 docs/protocol.md 第一節（A2A server 層規格）實作。
"""

from __future__ import annotations

import asyncio

from a2a.server.agent_execution import AgentExecutor
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import (
    add_a2a_routes_to_fastapi,
    create_agent_card_routes,
    create_jsonrpc_routes,
    create_rest_routes,
)
from a2a.server.tasks import InMemoryTaskStore
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentSkill,
    Artifact,
    Part,
    Task,
    TaskArtifactUpdateEvent,
    TaskState,
    TaskStatus,
    TaskStatusUpdateEvent,
)

from dsh_client import DshClient


def _extract_text(message) -> str:
    """從 A2A Message 取出純文字（join 所有 text parts）。"""
    parts = getattr(message, "parts", None) or []
    texts = [p.text for p in parts if getattr(p, "text", None)]
    return "\n".join(texts) if texts else ""


class DshAgentExecutor(AgentExecutor):
    """A2A SendMessage → DshClient.prompt_context → task result。"""

    def __init__(self, client: DshClient) -> None:
        self.client = client

    async def execute(self, context, event_queue) -> None:
        task_id = context.task_id
        context_id = context.context_id or ""
        text = _extract_text(context.message)

        # 非同步 task 模型：先發布 working，讓 SendMessage 立即有回應
        await event_queue.enqueue_event(Task(
            id=task_id,
            context_id=context_id,
            status=TaskStatus(state=TaskState.TASK_STATE_WORKING),
        ))

        try:
            # DSH SDK 是同步阻塞，丟 thread 執行，避免卡住 event loop
            outcome = await asyncio.to_thread(
                self.client.prompt_context, context_id, text
            )
            artifact = Artifact(
                artifact_id=f"{task_id}-artifact",
                name="dsh-response",
                parts=[Part(text=outcome.final_response or "")],
            )
            await event_queue.enqueue_event(TaskArtifactUpdateEvent(
                task_id=task_id,
                context_id=context_id,
                artifact=artifact,
                last_chunk=True,
            ))
            await event_queue.enqueue_event(TaskStatusUpdateEvent(
                task_id=task_id,
                context_id=context_id,
                status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED),
            ))
        except Exception as exc:
            # 失敗：先附加錯誤訊息 artifact，再標記 failed
            err_artifact = Artifact(
                artifact_id=f"{task_id}-error",
                name="dsh-error",
                parts=[Part(text=f"DSH 執行失敗：{exc}")],
            )
            await event_queue.enqueue_event(TaskArtifactUpdateEvent(
                task_id=task_id,
                context_id=context_id,
                artifact=err_artifact,
            ))
            await event_queue.enqueue_event(TaskStatusUpdateEvent(
                task_id=task_id,
                context_id=context_id,
                status=TaskStatus(state=TaskState.TASK_STATE_FAILED),
            ))

    async def cancel(self, context, event_queue) -> None:
        await event_queue.enqueue_event(TaskStatusUpdateEvent(
            task_id=context.task_id,
            context_id=context.context_id or "",
            status=TaskStatus(state=TaskState.TASK_STATE_CANCELED),
        ))


def build_agent_card() -> AgentCard:
    """依 docs/protocol.md 1.1 規格建立 Agent Card。"""
    return AgentCard(
        name="dsh-bridge",
        description="DeepSeek Harness bridge — 把 A2A 任務轉送給 DSH agent 執行",
        version="0.1.0",
        capabilities=AgentCapabilities(streaming=True, push_notifications=False),
        default_input_modes=["text"],
        default_output_modes=["text"],
        skills=[
            AgentSkill(id="obsidian", name="Obsidian 操作", description="讀寫 Summer_sync vault"),
            AgentSkill(id="research", name="研究與查證", description="網路查證、文件分析"),
        ],
    )


def create_app(client: DshClient):
    """組裝 FastAPI app，掛上 A2A routes（Agent Card + JSON-RPC + REST）。"""
    from fastapi import FastAPI

    card = build_agent_card()
    executor = DshAgentExecutor(client)
    handler = DefaultRequestHandler(
        agent_executor=executor,
        task_store=InMemoryTaskStore(),
        agent_card=card,
    )
    app = FastAPI()
    add_a2a_routes_to_fastapi(
        app,
        agent_card_routes=create_agent_card_routes(card),
        jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url="/"),
        rest_routes=create_rest_routes(handler),
    )
    return app


def main() -> None:
    import os

    import uvicorn

    data_dir = os.environ.get("HCD_DATA_DIR", "/var/lib/hcd")
    client = DshClient(
        session_root=os.path.join(data_dir, "sessions"),
        mapping_path=data_dir,
        request_timeout_seconds=600,
    )
    app = create_app(client)
    uvicorn.run(app, host="127.0.0.1", port=9902)


if __name__ == "__main__":
    main()
