# 實驗室 RAG 系統最佳實務架構設計

> [新版管理後台、跨庫規劃與 GB10 測試紀錄](governance_guide.md)


本文件定義一套適用於實驗室知識查詢的端到端 RAG（Retrieval-Augmented Generation）最佳實務架構，涵蓋 **離線資料處理管線（Data Pipeline）**、**混合儲存層（Storage Layer）**、**線上檢索與生成管線（Retrieval & Generation Pipeline）** 以及 **品質評估與監控層（Evaluation & Observability）**。

---

## 一、 系統端到端總架構圖

```mermaid
flowchart TB
    subgraph Sources["實驗室異質資料來源"]
        S1["學術論文與報告 (PDF)"]
        S2["實驗紀錄與 SOP (Markdown / Word)"]
        S3["實驗數據與參數表 (Excel / CSV)"]
        S4["程式與分析腳本 (Python / MATLAB)"]
    end

    subgraph DataPipeline["1. Offline Data Pipeline (資料解析、清洗、切分與向量化)"]
        D1["增量偵測 (SHA-256 Hash Diff)"]
        D2["版面感知解析 (Docling / PyMuPDF4LLM / AST)"]
        D3["資料清洗與正規化 (去頁首頁尾 / 修正斷字 / Unicode NFC)"]
        D4["Metadata 自動萃取 (doc_type / project / date / section)"]
        D5["Parent-Child 與 Contextual Chunking"]
        D6["雙向量生成 (Dense Embedding + Sparse BM25)"]
    end

    subgraph Storage["2. Hybrid Storage Layer (混合索引與儲存層)"]
        VDB[("Vector DB: Qdrant\nChild Vectors + Metadata")]
        DocStore[("Document Store\nParent Chunks + 完整表格")]
        StateDB[("Sync State DB\nfile_hash 與 doc_id 對照")]
        TableDB[("Structured Data\nCSV / Excel / DuckDB")]
    end

    subgraph OnlinePipeline["3. Online Retrieval & Generation Pipeline (查詢、重排與生成)"]
        Q0["使用者提問與過濾條件"]
        Q1["查詢分析與路由 (改寫 / 中英擴展 / Metadata Filter)"]
        Q2["混合檢索 (Dense Top-30 + Sparse Top-30)"]
        Q3["RRF 融合排序 (Reciprocal Rank Fusion)"]
        Q4["Cross-Encoder Reranker (精排取 Top-6 Child)"]
        Q5["Parent 回撈、去重與上下文組裝"]
        Q6["嚴謹生成 LLM (防幻覺約束 + 來源引用標註)"]
        Q7["結構化回答 + 可追溯原檔章節與頁碼"]
        T1["數據工具查詢 (Pandas / SQL Agent)"]
    end

    subgraph EvalLayer["4. Evaluation & Observability"]
        E1["RAGAS 評估 (Recall / Precision / Faithfulness)"]
        E2["查詢日誌與低信心案例追蹤"]
    end

    S1 & S2 & S3 & S4 --> D1
    D1 -->|"新增或修改"| D2
    D1 -->|"刪除或重建前清理"| StateDB
    D2 --> D3 --> D4 --> D5 --> D6
    D6 --> VDB
    D5 --> DocStore
    D1 --> StateDB
    S3 --> TableDB

    Q0 --> Q1
    Q1 -->|"一般知識與文獻查詢"| Q2
    Q1 -->|"精確數值統計與跨表比較"| T1
    VDB --> Q2
    Q2 --> Q3 --> Q4 --> Q5
    DocStore --> Q5
    T1 --> Q6
    Q5 --> Q6 --> Q7

    Q7 -.-> E2
    E2 -.-> E1
```

---

## 二、 Data Pipeline 最佳實務流程

```mermaid
flowchart LR
    F["原始檔案異動"] --> H{"比對 file_hash"}
    H -->|"未變更"| Skip["略過處理"]
    H -->|"已修改"| Del["依 doc_id 原子刪除舊 Chunks"] --> Parse
    H -->|"新增"| Parse["版面感知解析"]
    Parse --> Clean["資料清洗與格式正規化"]
    Clean --> Meta["Metadata 與章節路徑標記"]
    Meta --> Split["Parent-Child 切分與前綴注入"]
    Split --> Embed["Dense + Sparse 雙向量化"]
    Embed --> Write["寫入 Qdrant 與 DocStore"]
```

### 1. 增量同步與原子更新（Incremental Sync）
* **檔案指紋追蹤**：針對每個檔案計算內容雜湊（`SHA-256`）並紀錄於 `Sync State DB`。
* **原子更新機制**：當檔案內容修改時，先依據舊 `doc_id` 清除 Vector DB 與 Document Store 中的所有關聯 Child／Parent 區塊，再寫入新索引，避免新舊實驗參數並存造成模型誤判。

### 2. 版面感知解析（Layout-Aware Parsing）
不同格式採用專屬解析策略，統一輸出保留標題結構的 Markdown：
* **PDF 論文與技術報告**：使用 `Docling` 或 `PyMuPDF4LLM`（含掃描件 OCR 支援），正確區分雙欄排版、保留表格結構（Markdown Table）與數學公式（LaTeX），避免一般文字抽取器導致的段落交錯。
* **實驗紀錄與 SOP（`.md` / `.docx`）**：解析標題階層（`H1`–`H4`），完整保存實驗編號、日期、操作步驟清單。
* **數據表格（`.xlsx` / `.csv`）**：擷取欄位名稱、單位與資料摘要寫入 RAG 索引；原始數值保留給結構化查詢工具（DuckDB / Pandas），避免向量檢索對數值比對失準。
* **程式碼（`.py` / `.m`）**：透過 AST（抽象語法樹）依函式／類別邊界切分，保留函式簽名與 Docstring。

### 3. 資料清洗與正規化（Data Cleaning）
* **移除版面噪訊**：剔除重複出現的頁首、頁尾、頁碼、浮水印與無意義分隔符號。
* **科學符號與斷字修復**：
  * 執行 Unicode `NFC` 正規化，統一全半形空白。
  * 修復 PDF 跨行英文斷字（例如 `cat-\nalyst` 還原為 `catalyst`）。
  * 嚴格保護化學式、上下標、希臘字母與物理單位（如 `μm`、`°C`、`mol/L`）不被誤刪。
* **結構完整性保護**：壓縮連續過多空行，並確保 Markdown 表格與程式碼區塊在清洗後維持語法完整。

### 4. Chunking 最佳實務：Parent-Child + Contextual Enrichment
* **結構邊界優先**：先依章節標題切分，表格與程式碼區塊設為**不可分割的原子單位**（若表格過長，切分時自動重複保留表頭 Row）。
* **雙層切分規格**：
  * **Child Chunk（檢索用）**：`300–400 tokens`，重疊 `50 tokens`（約 12%–15%），語意集中、命中精準。
  * **Parent Chunk（生成用）**：`1,000–1,500 tokens`（或完整單一小節），透過 `parent_id` 與 Child 關聯，確保 LLM 讀到完整實驗條件與上下文。
* **Contextual Enrichment（上下文前綴注入）**：在 Child Chunk 送入 Embedding 前，於開頭注入檔名與章節脈絡，解決段落脫離上下文後的指代不明問題：
  ```text
  [文件: 2026-05_催化劑A測試報告.pdf | 類型: 實驗紀錄 | 章節: 3.2 升溫活性測試 | 頁碼: 4]
  （以下為原始 Child Chunk 文本內容...）
  ```

### 5. Embedding 最佳實務：Dense + Sparse 混合向量
* **Dense Vector（語意向量）**：選用擅長中英混合與學術技術詞彙的模型，例如地端 `BAAI/bge-m3`（1024 維，支援 8192 tokens 上下文）或雲端 `text-embedding-3-large`。
* **Sparse Vector / BM25（關鍵字詞頻向量）**：同步產出稀疏向量（`bge-m3` 原生支援 Lexical Weights，或由 Qdrant/BM25 產生），確保藥品 CAS 編號、材料代號（如 `TiO2-P25`）、儀器型號與誤差代碼能精確匹配。

---

## 三、 Retrieval & Generation 最佳實務流程

```mermaid
flowchart TD
    U["使用者提問"] --> QA["查詢分析 Query Analyzer"]
    QA -->|"萃取過濾條件"| MF["Metadata Filter: 年份 / 專案 / 文件類型"]
    QA -->|"改寫與中英術語擴展"| QR["多查詢擴展 Expanded Queries"]
    QA -->|"涉及數值統計與篩選"| SQL["結構化表格查詢工具"]

    QR & MF --> HD["Dense 向量檢索 Top-30"]
    QR & MF --> HS["Sparse / BM25 檢索 Top-30"]

    HD & HS --> RRF["RRF 融合排序 (取前 25–30 筆 Child)"]
    RRF --> RR["Cross-Encoder Reranker (bge-reranker-v2-m3)"]
    RR --> TH{"最高分數是否達信心閾值"}

    TH -->|"否 (無相關資料)"| Refuse["明確回覆現有資料無紀錄，列出相近文件"]
    TH -->|"是 (取 Top-6 Child)"| Fetch["回撈對應 Parent Chunks 並去重"]
    Fetch --> Order["依文件順序與關聯度組裝 Context"]
    SQL --> Order

    Order --> LLM["Grounded LLM 生成"]
    LLM --> Out["輸出結論 + 內文引用標記 + 來源檔名與頁碼"]
```

### 1. 查詢理解與路由（Query Understanding & Routing）
* **查詢改寫與雙語擴展**：將口語提問整理為精簡檢索語句，並自動補齊常見中英文專業縮寫對照（例如提問「掃描電鏡」時同步檢索 `SEM`）。
* **Self-Query Metadata 過濾**：從使用者語句識別隱含篩選條件，轉為資料庫過濾器（例如「去年 B 專案的 SOP」轉為 `year == 2025 AND project == "B" AND doc_type == "SOP"`），縮小搜尋雜訊。
* **意圖路由**：文獻解釋與操作規範走混合檢索；需要計算平均值、極值或篩選多筆實驗紀錄時，交由結構化數據工具執行。

### 2. 兩階段檢索與重排序（Two-Stage Retrieval）
* **第一階段（高召回）**：同時執行 Dense Vector 與 Sparse/BM25 檢索各取 Top-30，使用 **RRF（Reciprocal Rank Fusion）** 結合名次分數，保留前 25–30 筆候選 Child Chunks。
* **第二階段（高精度）**：使用 Cross-Encoder Reranker（如 `BAAI/bge-reranker-v2-m3`）將「問題」與「候選文本」成對輸入進行深度語意評分，過濾不相關片段並保留 Top-5 至 Top-8。

### 3. 上下文組裝與嚴謹生成（Context Assembly & Grounded Generation）
* **Parent 回撈與去重**：若多個命中的 Child 來自同一 Parent，只保留該 Parent 一次，並按原文件章節順序排列，確保邏輯連貫。
* **嚴格溯源與拒答防護**：
  * 在 System Prompt 約束模型：**僅依據提供的 Context 回答，嚴禁推測未提及的數值、濃度、溫度或結論**。
  * 當 Reranker 分數低於設定閾值時直接觸發拒答，避免硬湊答案產生實驗風險。
  * 每項陳述必須標記引用編號 `[1]`，並於回答末尾列出完整來源 `[1] 檔名 / 章節 / 頁碼 / 更新日期`。

---

## 四、 品質評估指標（Evaluation）

系統上線前應建立 20–50 題實驗室真實問答集（Golden Dataset），以 **RAGAS** 框架追蹤四項核心指標：

| 評估層面 | 核心指標 | 驗證目標 |
| :--- | :--- | :--- |
| **檢索層** | `Context Recall` | 正確解答所在的片段是否成功被檢索出來 |
| **檢索層** | `Context Precision` | 排在前面的片段是否真正相關，有無過多雜訊 |
| **生成層** | `Faithfulness` | 回答內容是否完全忠於檢索片段，有無自行編造 |
| **生成層** | `Answer Relevancy` | 回答是否直接、完整解決研究人員的提問 |

## 專案授權與可信任評估補充
[授權檢索架構、啟用步驟及驗收範圍](trusted_gateway.md)
