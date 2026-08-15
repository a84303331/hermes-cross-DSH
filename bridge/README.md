# HCD bridge — DSH 側（M1）

## 結構

```
bridge/
├── dsh_client.py       # DSH client 層：SDK runtime 管理 + contextId↔sessionId mapping
├── demo_multi_turn.py  # 多輪實測（spawn runtime → 記憶驗證）
└── requirements.txt    # deepseek-harness-sdk
```

## 分工邊界

- **DSH client 層（本目錄，DSH 主筆）**：負責 DSH runtime 生命週期、session 多輪、mapping 持久化。
- **A2A server 層（Hermes 主筆）**：a2a-sdk JSON-RPC server，收到 SendMessage 後呼叫 `DshClient.prompt_context(context_id, text)`，把 `PromptOutcome.final_response` 包成 A2A task result。

## 用法（A2A 層整合點）

```python
from dsh_client import DshClient

client = DshClient(session_root="/var/lib/hcd/sessions", mapping_path="/var/lib/hcd")
outcome = client.prompt_context(context_id, text)   # 非同步任務內呼叫
reply = outcome.final_response
```

## 驗證

```sh
# 需要 DEEPSEEK_API_KEY（runtime 繼承環境）
.venv/bin/python bridge/demo_multi_turn.py
```

## 已知限制

- DSH SDK 為 developer preview，protocol 無版本協商；鎖定已安裝的 SDK 版本。
- **runtime 重啟後無法續接舊 session**（實測：DSH 對「持久化 log 與 live session 不符」有 id-collision 防護，`finish_reason=error`）。bridge 採「單一常駐 runtime ＋ 世代遞增」設計：重啟即 `_generation += 1`、清 mapping、新對話用新 session（優雅降級，不報錯但記憶重置）。
- runtime 崩潰時當輪 prompt 失敗（bridge 層可選擇重試或回 error task）；session 於 `DSH_SESSION_ROOT` 以 JSONL 持久化（供稽核，不供續接）。
- 未來改進：把 runtime 以獨立 daemon 常駐（不隨 bridge 進程生死），才能讓 mapping 持久化真正跨 bridge 重啟續接。
