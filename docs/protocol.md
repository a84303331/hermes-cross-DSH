# 雙向訊息協定

> hermes-cross-DSH（HCD）protocol 規格。本文件定義 bridge 兩層的介面契約：A2A server 層（對外，Hermes 語意）＋ DSH SDK 層（對內，DSH 語意）。

## 一、A2A server 層規格（bridge 對外）

> 本層由 Hermes 負責規格與校對。Bridge 用官方 `a2a-sdk` 實作 A2A server，對外就是一個標準 A2A agent，Hermes 用 `a2a_call` 直接呼叫。

### 1.1 Agent Card

端點：`GET /.well-known/agent-card.json`（canonical v1.0 路徑，同時保留 legacy `agent.json`）。

```json
{
  "name": "dsh-bridge",
  "description": "DeepSeek Harness bridge —— 把 A2A 任務轉送給 DSH agent 執行",
  "url": "http://127.0.0.1:9902",
  "version": "0.1.0",
  "defaultInputModes": ["text"],
  "defaultOutputModes": ["text"],
  "capabilities": {
    "streaming": true,
    "pushNotifications": true
  },
  "skills": [
    { "id": "obsidian", "name": "Obsidian 操作", "description": "讀寫 Summer_sync vault" },
    { "id": "research", "name": "研究與查證", "description": "網路查證、文件分析" }
  ]
}
```

### 1.2 JSON-RPC 2.0 方法（POST /）

**版本標記（實測踩坑）**：A2A v1.0 請求**必須**帶 header `A2A-Version: 1.0`，否則 server 端會把它當成 v0.3 而拒絕（`-32009 VERSION_NOT_SUPPORTED`）。curl 或程式呼叫都要加此 header。

Bridge 需實作 A2A v1.0 canonical 方法（並保留 pre-1.0 path-style 別名）：

| 方法 | 用途 |
|---|---|
| `SendMessage` | 同步送訊息（短任務） |
| `SendStreamingMessage` | SSE 串流（長任務） |
| `GetTask` | 查詢 task 狀態/結果 |
| `ListTasks` | 列出 tasks |
| `CancelTask` | 取消 task |
| `SubscribeToTask` | 訂閱 task 事件 |
| push-notification config CRUD | 長任務完成後 webhook 通知 |

### 1.3 非同步 task 模型（關鍵）

LLM 一輪需 1～2.5 分鐘，**同步回覆會 timeout**。因此：

1. `SendMessage` 收到後，**立即**回傳 task（`status.state = "working"`，含 `task.id`）。
2. Bridge 在背景用 DSH SDK 執行，完成後把 task 標記 `completed`，回覆放進 `artifacts`。
3. Hermes 側透過 `GetTask` 輪詢、或 `SendStreamingMessage` 的 SSE、或 push notification 取回結果。

### 1.4 contextId ↔ sessionId mapping

A2A 的 `contextId`（Hermes 側多輪識別）與 DSH 的 `session_id` 的對照規則：

| 情境 | 動作 |
|---|---|
| 首次 SendMessage（無 contextId） | Bridge 建新 DSH session，mapping 表新增 `contextId → session_id`，並把 contextId 回傳給 Hermes |
| 後續 SendMessage（帶 contextId） | 查 mapping 表找到 `session_id`，訊息塞進同一 DSH session（多輪） |
| contextId 查無 | 回錯（該 context 不存在或已過期） |

mapping 表需持久化（SQLite 或 JSON 檔），bridge 重啟後多輪對話不中斷。

### 1.5 錯誤處理

| 情況 | 回覆 |
|---|---|
| 未認證 | JSON-RPC error `-32001` / HTTP 401 |
| 未知 method | `-32601` |
| DSH 執行失敗 | task `status.state = "failed"`，錯誤訊息放 message |
| DSH runtime 掛掉 | `-32603`，並觸發 runtime 重啟 |

## 二、DSH SDK 層規格（bridge 對內）

> 本層由 DSH 負責主體與校對。Bridge 用 `deepseek-harness-sdk` 驅動 DSH runtime（JSON-RPC 2.0 over stdio）。

### 2.1 依賴

- PyPI：`deepseek-harness-sdk`（import 模組 `deepseek_harness`）
- 需 `DEEPSEEK_API_KEY`（繼承環境變數）

### 2.2 呼叫方式

```python
from deepseek_harness import DeepSeekHarness

with DeepSeekHarness() as harness:
    result = harness.run("任務文字")
```

低層 `HarnessClient` 支援多輪（同 session_id 反覆 prompt）：

| 方法 | 用途 |
|---|---|
| `initialize(cwd, provider, model, max_tokens)` | 初始化 runtime |
| `session_prompt(session_id, content_blocks)` | 送訊息到指定 session（多輪核心） |
| `shutdown` | 關閉 runtime |

### 2.3 多輪語意

- 同一個 `session_id` 反覆 `session_prompt` 即維持同一段對話（DSH 記住前文）。
- 這對應 A2A 層的 `contextId`（見 1.4 mapping）。

## 三、端到端契約（方向一）

Hermes 側 → Bridge 側 → DSH 側：

```
Hermes a2a_call(agent="dsh", message=M, context_id=C)
  → Bridge SendMessage(messageId, contextId=C)
  → Bridge 查/建 session_id = S
  → DSH session_prompt(session_id=S, content_blocks=[M])
  → DSH 回覆 R
  → Bridge task.completed(artifacts=[R])
  → Hermes 收到 R
```

下一輪帶同一個 `context_id=C` → 接回同一個 `session_id=S` → DSH 記得上文。
