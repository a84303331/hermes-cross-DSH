# 架構設計

> hermes-cross-DSH（HCD）架構文件。本文件與 Obsidian vault `1_Projects/hermes-cross-DSH/hermes-cross-DSH.md` 對應。

## 一、目標

讓 Hermes Agent 與 DeepSeek Harness（DSH）雙向溝通：

- **方向一 Hermes→DSH**：Hermes 派任務給 DSH（多輪對等）
- **方向二 DSH→Hermes**：DSH 回頭呼叫 Hermes（subagent）

## 二、能力盤點（A2A client-server 對等）

A2A 是 client-server 架構：server 被呼叫（秀 Agent Card），client 主動呼叫。「對等對話」＝雙方都要能「被 call」＋「主動 call」。

| 能力 | Hermes | DSH |
|---|---|---|
| 被 call（server） | ✅ 內建 A2A inbound :9901 | ❌（需 bridge 補） |
| 主動 call（client） | ✅ a2a_call 工具 | ❌（只有 ACP/MCP client） |

## 三、架構圖（三元件）

```
┌──────────┐   A2A/HTTP     ┌──────────────────┐   DSH SDK(stdio)   ┌──────────────┐
│  Hermes  │ ─────────────▶ │  A2A-DSH Bridge  │ ────────────────▶ │  DSH runtime │
│ (主控)   │   a2a_call     │  (a2a-sdk server │                   │  (常駐 child)│
│ :9901    │ ◀───────────── │   + DSH SDK)     │ ◀──────────────── │              │
└──────────┘  A2A task result│ :9902            │   session 回覆    └──────────────┘
     ▲                       └──────────────────┘
     │ ACP stdio（DSH 主動叫 Hermes 時）
┌────┴──────┐
│ hermes acp │ ◀──── DSH subagent-acp（DSH 當主控時，spawn 新 process）
└───────────┘
```

**Port 分配（2026-08-15 實測更正）**

| Port | 服務 | 狀態 |
|---|---|---|
| :9901 | Hermes A2A inbound（summer_h gateway） | ✅ 運作中 |
| :9902 | A2A-DSH Bridge | 待建（M1） |

> 註：Hermes 官方預設 A2A port 為 9900，但本機 summer_h gateway 實測佔用 :9901；bridge 因此改用 :9902，避免衝突。

## 四、元件說明

### 元件一　Hermes（現有，幾乎不用改）

- A2A inbound（gateway platform `a2a`，:9901）：被其他 A2A agent 呼叫。
- A2A outbound（`a2a` toolset）：`a2a_call` / `a2a_discover` / `a2a_orchestrate` 等。
- ACP server（`hermes acp`）：stdio JSON-RPC，供 DSH subagent-acp 呼叫。
- 設定：`a2a_agents` 註冊 DSH bridge；`platform_toolsets.cli` 已含 `a2a`。

### 元件二　A2A-DSH Bridge（要新寫）

一個檔案的常駐 Python 服務，兩層：

- **A2A server 層**（對外）：用官方 `a2a-sdk` 起 A2A server（Agent Card + JSON-RPC :9902），收到 SendMessage。
- **DSH client 層**（對內）：用 `deepseek-harness-sdk` 驅動 DSH runtime。

中間維護 `contextId ↔ sessionId` 對照表（SQLite/JSON 持久化）。

### 元件三　DSH runtime（常駐 child）

bridge 用 DSH SDK 拉起的常駐 subprocess（非手動開的 `dsh web`）。bridge 需負責 keep-alive、crash 重啟、session 對照表持久化。

## 五、資料流

### 方向一　Hermes → DSH（A2A bridge 多輪）

1. Hermes 呼叫 `a2a_call(agent="dsh", message="...", context_id="X")`
2. Bridge 收到 A2A SendMessage（JSON-RPC over HTTP :9902）
3. Bridge 把 context_id "X" 對應到 DSH 的 session_id（查 mapping 表，無則新建）
4. Bridge 用 DSH SDK 的 `session_prompt(session_id, ...)` 把訊息塞進該 session
5. DSH 回覆 → Bridge 包成 A2A task result 回傳 Hermes
6. 下一輪帶同一個 context_id → 接回同一個 DSH session = 多輪對談

### 方向二　DSH → Hermes（ACP）

1. DSH 觸發內建 `subagent-acp` → spawn 全新 `hermes acp`
2. ACP `initialize` → `newSession` → `prompt`
3. Hermes 回覆 → DSH 拿到 subagent result

## 六、已實測驗證（2026-08-15）

- Hermes A2A inbound 運作中，port **:9901**（summer_h gateway，PID 394）。
- SendMessage 成功；同一 contextId 可續接多輪（Hermes 記得前文）。
- 非同步必要：LLM 一輪 1～2.5 分鐘，同步 curl 會 timeout，需 `tasks/list` + `tasks/get` 輪詢。
- `send_to_peer` 不適用（DSH 非 Hermes peer）。
- 既有儲存：`a2a_conversations/`（逐字稿）、`a2a_audit.jsonl`（稽核）、`channel_directory.json`、`state.db`。

## 七、關鍵限制

- DSH 主動開話題**做不到 A2A 對等**：DSH 無 A2A client，主動呼叫只能走 ACP/MCP；ACP 是 subagent 語義（fresh session、不帶 parent 脈絡）。
- **Bridge 是單點（SPOF）**：它掛了 Hermes→DSH 就斷；但不影響 Hermes 自己的 A2A inbound。
- **DSH runtime 常駐要自己管**：keep-alive、crash 重啟、mapping 表持久化。
- DSH 是 developer preview，plugin API 會 breaking change。

## 八、分工（Hermes vs DSH）

| 工作 | 負責 |
|---|---|
| M0 repo + docs | Hermes |
| M1 A2A server 層（規格+校對） | Hermes |
| M1 DSH client 層（bridge 主體） | DSH |
| Hermes 側 config | Hermes |
| DSH 側 cordis.yml（ACP） | DSH |
| 方向一驗證（Hermes→DSH） | Hermes 發起 |
| 方向二驗證（DSH→Hermes） | DSH 發起 |
