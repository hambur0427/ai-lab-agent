# Lab Agent Service

Lab Agent Service 是實驗室內部的知識與 Agent 服務。系統結合文件檢索、模型推論、郵件整合與 Agent 管理，讓使用者和後續開發的 Agent 能取得授權範圍內的資料。

## 系統架構

```mermaid
flowchart TD
    User[使用者] --> UI[Next.js 網頁介面]
    UI --> API[FastAPI 服務]
    Agent[Agent 或外部服務] --> API

    API --> Auth[帳號驗證與授權]
    API --> Registry[Agent Registry]
    API --> RAG[RAG 檢索服務]
    API --> Mail[郵件整合]

    Registry --> RegistryDB[(Agent 名錄)]
    Registry -->|受限管理連線| Stalwart[Stalwart Mail Server]
    Stalwart --> AgentMailbox[Agent 專屬信箱]

    Documents[PDF / Markdown 文件] --> Ingest[解析、清理與分段]
    Ingest --> Embed[Embedding]
    Embed --> Qdrant[(Qdrant 向量索引)]
    Ingest --> SQLite[(SQLite 文件與段落)]

    RAG --> Query[查詢分析與混合檢索]
    Query --> Qdrant
    Query --> Rerank[重排序]
    Rerank --> SQLite
    RAG --> LLM[模型推論服務]
    Embed --> LLM

    Mail --> Gmail[Gmail OAuth]
    Mail --> LocalMail[本地 Agent Mail 與 SQLite]
```

圖中 Stalwart 與本地 Agent Mail 是目前各自存在的郵件元件。Agent Registry 透過受限的管理連線，為新 Agent 配置 Stalwart 信箱與郵件憑證。Gmail 使用者透過 OAuth 授權連接自己的信箱。

## 資料流程圖 DFD

下圖依照系統現況繪製。箭頭表示資料流，虛線表示系統邊界。圖中的授權檢查與信箱配置依各服務實際設定執行。

![Lab Agent Service 資料流程圖](docs/dfd.svg)

### 資料流與存取介面

| 資料流 | 主要資料 | 存取介面或邊界 |
| --- | --- | --- |
| 使用者與應用 | 登入資料、查詢、上傳文件、回答 | Web 介面與 FastAPI |
| 文件索引 | 文件內容、段落、向量 | 文件處理程序與本地儲存 |
| RAG 與模型 | 查詢、向量、參考段落、生成內容 | 模型服務 API，跨主機傳送 |
| Agent Registry | Token、能力、心跳、名錄 | FastAPI；管理操作限制本機 |
| 信箱配置 | 信箱名稱、配置結果、一次性 API Key | 受限 SSH 指令，跨至 Stalwart 主機 |
| Gmail 整合 | OAuth 授權、Token 與郵件內容 | HTTPS，跨至 Google 服務 |
| 本地 Agent Mail | 本地郵件與規則 | 本機 SMTP 及 SQLite |

權限政策為可選設定，未啟用時不應將圖中的專案授權視為已強制執行。GB10 是目前使用的模型服務，實際模型與部署位置可依設定改變。

## 主要元件

| 元件 | 功能 |
| --- | --- |
| **網頁介面** | 提供聊天、文件、帳號與 Agent 管理畫面。 |
| **FastAPI 服務** | 提供登入、檢索、聊天、郵件整合與管理 API。 |
| **文件處理** | 解析 PDF、Markdown，清理內容並切分成父段落與子片段。 |
| **RAG 檢索** | 分析查詢，結合語意與關鍵字搜尋，重排序結果後組合參考內容。 |
| **Qdrant 與 SQLite** | Qdrant 保存檢索用向量索引，SQLite 保存文件資訊、段落與應用資料。 |
| **模型推論服務** | 提供回答生成及可設定的向量模型；實驗室目前使用 GB10 模型服務。 |
| **Agent Registry** | 管理 Agent 身分、能力描述、狀態與心跳，供已授權 Agent 查詢名錄。 |
| **Stalwart Mail Server** | 提供 Agent 信箱，建立 Agent 時配置信箱及郵件 API Key。 |
| **Gmail 整合** | 支援使用者透過 OAuth 連接 Gmail，搜尋及讀取授權郵件。 |
| **本地 Agent Mail** | 使用本機 SMTP 與 SQLite 保存 Agent 郵件及相關規則。 |

## Agent 管理

管理員可以建立或編輯 Agent，設定職責與能力，並管理 Registry Token。建立新 Agent 時，系統會向 Stalwart 配置信箱及郵件 API Key。

Agent 可使用 Registry Token 查詢已啟用的 Agent 名錄並回報心跳。能力清單用於探索，實際工具使用權限需要另行管理。Registry 提供身分與探索功能，Agent 的任務執行仍需由對應的執行程序負責。

## 文件

- [Agent Registry 說明](docs/agent-registry.md)
- [系統架構文件](docs/lab_rag_architecture.md)
- [本地 RAG 規格](docs/local_rag_spec.md)
