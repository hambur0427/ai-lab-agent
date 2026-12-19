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

下圖呈現目前程式中主要的資料處理、儲存與跨系統資料流。虛線框表示系統邊界，圓角節點表示處理程序，方框表示外部實體，資料庫符號表示資料儲存。箭頭旁的文字表示資料內容或存取介面。

```mermaid
flowchart LR
    U[使用者／管理員]
    A[外部 Agent]
    G[Gmail / Google OAuth]
    M[GB10 模型服務]

    subgraph LAB["系統邊界｜Lab Agent Service"]
        direction TB
        P1([1. 身分驗證與權限檢查])
        P2([2. 文件解析與索引])
        P3([3. 查詢分析與檢索])
        P4([4. 回答生成])
        P5([5. Agent 名錄管理])
        P6([6. Gmail 郵件整合])
        P7([7. 本地 Agent Mail])

        D1[(D1 帳號與應用資料｜SQLite)]
        D2[(D2 文件及父段落｜SQLite)]
        D3[(D3 子片段向量與索引｜Qdrant)]
        D4[(D4 Agent 名錄與操作紀錄｜SQLite)]
        D5[(D5 本地 Agent 郵件｜SQLite)]
        D6[(D6 權限政策｜本機檔案)]
    end

    subgraph MAIL["系統邊界｜Stalwart Mail Server"]
        P8([8. 信箱與 API Key 配置])
        D7[(D7 信箱與郵件資料)]
    end

    U -->|登入資料、文件或查詢｜Web / API| P1
    A -->|Registry Token、探索與心跳｜API| P5
    P1 -->|帳號驗證資料| D1
    D1 -->|帳號與角色| P1
    D6 -->|專案授權政策｜啟用時| P1
    P1 -->|已驗證的文件| P2
    P1 -->|已驗證的查詢| P3
    P1 -->|管理員指令| P5
    P1 -->|郵件查詢| P6
    P1 -->|郵件請求| P7

    P2 -->|文件內容| M
    M -->|向量| P2
    P2 -->|文件資訊與父段落| D2
    P2 -->|子片段與向量| D3
    P3 -->|查詢文字| M
    M -->|查詢向量| P3
    P3 -->|檢索條件| D3
    D3 -->|候選片段| P3
    P3 -->|段落識別碼| D2
    D2 -->|授權參考段落| P3
    P3 -->|查詢與參考內容| P4
    P4 -->|提示與參考內容| M
    M -->|生成內容| P4
    P4 -->|回答與引用| U

    P5 -->|Agent 資料、心跳及操作事件| D4
    D4 -->|名錄與狀態| P5
    P5 -->|名錄與狀態｜API| A
    P5 -->|信箱與金鑰配置｜SSH 受限指令| P8
    P8 -->|帳號、金鑰與郵件| D7
    P8 -->|配置結果及新金鑰| P5
    P5 -->|管理結果與一次性憑證| U

    P6 -->|OAuth 授權及郵件查詢｜HTTPS| G
    G -->|授權結果與郵件內容| P6
    P6 -->|OAuth Token| D1
    P6 -->|郵件查詢結果| U
    P7 -->|本地郵件與規則| D5
    D5 -->|郵件與規則| P7
    P7 -->|郵件查詢結果| U

    style LAB fill:#f8fafc,stroke:#64748b,stroke-dasharray: 6 4
    style MAIL fill:#f8fafc,stroke:#64748b,stroke-dasharray: 6 4
```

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
