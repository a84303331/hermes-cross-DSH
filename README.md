# hermes-cross-DSH

> 代號 **HCD** ｜ Hermes ↔ DeepSeek Harness（DSH）雙向溝通橋接

讓 [Hermes Agent](https://hermes-agent.nousresearch.com) 與 [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness)（DSH）互相派工、互補能力。

## 為什麼需要橋接

DSH 沒有 A2A（Agent2Agent）協議實作，對外只有：

- JSON-RPC-over-stdio 的 Python SDK（`deepseek-harness-sdk`）
- ACP client（`subagent-acp`）
- MCP client（`mcp-client`）

而 Hermes 完整支援 A2A（inbound server + outbound client）。本專案補上 DSH 缺的 A2A 介面，讓兩個 agent 雙向溝通。

## 架構總覽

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

## 元件

| 元件 | 角色 | 備註 |
|---|---|---|
| Hermes | 對談主控、A2A client | A2A inbound 在 **:9901** |
| A2A-DSH Bridge | 協議翻譯官 | A2A server **:9902** + DSH SDK client |
| DSH runtime | 實際幹活的 agent | bridge 用 DSH SDK 拉起的常駐 subprocess |

## 快速開始

前置：Python 3.11+、`uv`、`DEEPSEEK_API_KEY`、Hermes（已啟用 a2a toolset）。

詳細步驟見 [docs/architecture.md](docs/architecture.md) 與 [docs/protocol.md](docs/protocol.md)。

## 目錄結構

```
hermes-cross-DSH/
├── README.md
├── LICENSE            (MIT)
├── docs/
│   ├── architecture.md
│   └── protocol.md
├── bridge/            （A2A-DSH 橋接器，Python：a2a-sdk + deepseek-harness-sdk）
├── hermes-dsh/        （Hermes 側 SKILL.md + scripts/）
├── dsh-config/        （DSH 側 subagent-acp 設定 cordis.yml）
└── examples/
```

## 里程碑

- M0 骨架：repo + docs
- M1 方向一：A2A bridge（Hermes→DSH 多輪）
- M2 方向二：ACP（DSH→Hermes）
- M3 雙向整合測試

## 授權

MIT
