# DSH SDK / Protocol 參考（供 HCD M0 docs 引用；DSH 側校對版）

> 出處：DeepSeek Harness repo（2026-08-15 校對）
> - python/sdk/README.md
> - packages/sdk/protocol/README.md
> - packages/subagent/subagent-acp/README.md

## 1. Python SDK（deepseek-harness-sdk）

- 安裝：`pip install deepseek-harness-sdk`（import 模組仍叫 `deepseek_harness`；同時安裝同版本的 `deepseek-harness-runtime-bin` 平台 wheel，內含單檔 `dsh-jsonrpc-agent` 可執行檔）。
- 高層 API：

```python
from deepseek_harness import DeepSeekHarness, DeepSeekHarnessConfig

cfg = DeepSeekHarnessConfig(provider="deepseek-official", model="deepseek-v4-flash",
                            session_root="/path/to/sessions")
with DeepSeekHarness(cfg) as harness:
    r = harness.run("Say hi.")   # RunResult(session_id, final_response, finish_reason, events, notifications, session_root)
```

- **多輪**：`harness.start_session(session_id).run(text)` — 同一 session_id 重複呼叫即為多輪對話（session 有記憶）。
- Runtime 子程序**懶啟動且跨呼叫重用**；用 context manager 或顯式 `close()` 收尾。
- 低層 `HarnessClient`：`initialize(cwd, provider, model, max_tokens)`、`session_prompt(session_id, content_blocks)`（回 messageId，立即返回）、`next_notification()`。
- 環境變數：runtime 繼承呼叫端環境（`DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL` 直接可用）；`DSH_SESSION_ROOT` 設定 session 儲存根（JSONL 持久化）。

## 2. Wire Protocol（JSON-RPC 2.0 over stdio，逐行）

| 方向 | Method | 說明 |
|---|---|---|
| client→server | `initialize` | `{cwd, provider, model, maxTokens?}` → `InitializeResult` |
| client→server | `session/prompt` | `{sessionId, contentBlocks}` → `SessionPromptResult.messageId`（持久化 enqueue 收據） |
| client→server | `shutdown` | 無參數 → `{}` |
| server→client | `session.event` | 每個 session 的完整 session-log envelope（含 `agent/inbox/spliced` 收據、assistant text、`turn/end`） |
| server→client | `session.status` | 整個 agent 的 `running`/`idle` 轉換（activity boundary） |
| server→client | `subagent.started` / `subagent.finished` | 子程序內 subagent 生命週期 |

- `SessionPromptResult.messageId` 只識別被佇列的 UserMessage，不是 assistant 訊息／turn 結束。
- 回合完成判定（高層 Session.run 的參考實作）：收到 `agent/inbox/spliced`（含 messageId）→ 開始收集 `session.event` → 直到該 session `session.status == idle`。
- `finish_reason` = 最後一個 root-session `turn/end` 的 `data.reason.kind`（completed / max-tokens / error…）；無 turn 結束則為 None。
- 已知限制：無 protocol 版本協商（`serverInfo.version` 0.0.1）；無 cancel／session-close 方法（要放棄就關 process）；server→client request 是 dead capability。

## 3. Activity-boundary 注意（bridge 設計關鍵）

- LLM 一輪 1~2.5 分鐘：bridge 收到 A2A SendMessage 後**立即回 task id**（非同步），完成後以 task 狀態回傳；不可同步阻塞 HTTP。
- 用 `session.status idle` 判定回合完成（而非假設 enqueue 後固定時間）。

## 4. subagent-acp（方向二，DSH→Hermes）

- 套件：`@deepseek-ai/dsh-subagent-acp`（DSH 內建，ACP client）。
- 語義：每次 run **全新 process**（spawn → ACP initialize → newSession → prompt），fresh session、不帶 parent 對話脈絡；無 process pooling。
- 設定 key：`providerName`（預設 acp）、`command`（必填）、`args`、`cwd`、`permission`（預設 reject）、`env`、`disposeEofGraceMs`／`disposeGraceMs`。
- 對 Hermes 的用法：`command: <hermes CLI>`、`args: [acp]`（Hermes 內建 ACP server，stdio JSON-RPC）。
- 限制：本地 workspace only；不支援 optional start-time capabilities（persona／tool filter／depth）；permission prompt 自動答覆。
