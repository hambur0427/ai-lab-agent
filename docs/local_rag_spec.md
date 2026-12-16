# 實驗室 RAG 系統 — 全地端個人版實作規格書

針對「**全地端離線環境**」、「**PDF + Markdown 文件**」、「**個人單機使用**」的需求，本規格書將 [lab_rag_architecture.md](./lab_rag_architecture.md) 落地為免架設複雜伺服器即可運行的本地實作架構。

---

## 一、 全地端技術選型（免外部 API、免 Docker 亦可運行）

| 系統層級 | 選定技術 | 選用原因 |
| :--- | :--- | :--- |
| **程式環境** | Python 3.11+ (`aarch64` ARM64 環境) | 對應 GB10 Grace Blackwell 的 ARM64 架構；PyTorch/CUDA 套件需支援 `sm_121` |
| **PDF 解析** | `Docling`（全功能版面與表格 OCR） | GB10 記憶體充裕，可直接啟用高精準度雙欄排版、Markdown 表格與 LaTeX 公式解析 |
| **Markdown 解析** | `markdown-it-py` + 自訂 AST 切分 | 精準辨識 `#`–`####` 標題階層、表格與程式碼區塊 |
| **Embedding 模型** | `BAAI/bge-m3`（常駐本地 GPU） | 單一模型同時輸出 **Dense 向量（1024 維）** 與 **Sparse 權重**，擅長繁中與英文科技術語 |
| **Reranker 模型** | `BAAI/bge-reranker-v2-m3`（常駐本地 GPU） | 多語 Cross-Encoder 精排，支援設定最低信心閾值過濾雜訊 |
| **向量資料庫** | `Qdrant` 本地模式 (`QdrantClient(path=...)`) | 單機持久化至硬碟資料夾，原生支援 Dense + Sparse 混合檢索與 RRF 融合，不需啟動額外服務 |
| **Document & Sync DB** | `SQLite` | 單一 `.db` 檔案即可儲存 `file_hash` 增量狀態與 Parent Chunks 原文 |
| **本地 LLM 推論** | `Ollama`（MoE 模型或 `14B–32B` 量化模型） | ARM64 + 統一記憶體開箱即用；MoE 模型（低啟用參數量）在 GB10 上兼顧推論速度與品質 |
| **前端操作介面** | `Open WebUI`（透過 `server.py` OpenAI 相容介面）+ `CLI` | 直接掛載於 GB10 現有 Open WebUI，支援串流、專案分流與自動引用標註 |

---

## 二、 專案目錄結構規劃

```text
RAG/
├── docs/
│   ├── lab_rag_architecture.md     # 端到端架構圖與最佳實務
│   └── local_rag_spec.md           # 本規格書（地端個人版）
├── data/
│   └── raw/                        # 放置實驗室 PDF 與 Markdown 檔案（可依專案建子資料夾）
├── storage/                        # 本地索引資料（不納入版控）
│   ├── qdrant/                     # Qdrant 向量索引檔
│   └── rag.db                      # SQLite（增量狀態 + Parent Chunks）
├── src/
│   ├── config.py                   # 路徑、模型名稱、Chunk 大小、閾值設定
│   ├── ingestion/
│   │   ├── scanner.py              # SHA-256 增量偵測（新增 / 修改 / 刪除）
│   │   ├── parsers/
│   │   │   ├── pdf_parser.py       # Docling / PyMuPDF4LLM 版面解析
│   │   │   └── md_parser.py        # Markdown 標題階層與區塊解析
│   │   ├── cleaner.py              # 去頁首頁尾、修斷字、Unicode NFC、符號保護
│   │   ├── chunker.py              # Parent-Child + Contextual Prefix 切分
│   │   ├── embedder.py             # BGE-M3 Dense + Sparse 向量生成
│   │   └── pipeline.py             # 離線入庫主流程（含原子刪除與寫入）
│   ├── retrieval/
│   │   ├── query_analyzer.py       # 查詢改寫、自訂實驗室縮寫對照、Metadata 萃取
│   │   ├── hybrid_search.py        # Qdrant Dense + Sparse + RRF 檢索
│   │   ├── reranker.py             # BGE-Reranker-v2-m3 精排與閾值拒答判斷
│   │   └── context_builder.py      # Parent 回撈、去重、依原文件順序組裝
│   ├── generation/
│   │   ├── prompts.py              # 嚴謹引用與防幻覺 System Prompt
│   │   └── generator.py            # Ollama 本地生成與引用來源輸出
│   └── evaluation/
│       └── eval_ragas.py           # 本地 LLM/Embedding 驅動之 RAGAS 評估
├── terminology.yaml                # 實驗室中英專業術語與縮寫對照表（手動擴充）
├── server.py                       # FastAPI OpenAI 相容介面（供 Open WebUI 掛載）
├── app.py                          # Streamlit 備選問答介面
├── cli.py                          # 指令列工具（ingest / query / status）
└── pyproject.toml                  # 套件與環境依賴
```

---

## 三、 本地儲存 Schema 設計

### 1. SQLite (`storage/rag.db`)
* **`documents` 資料表**（增量同步與原子更新）：
  * `doc_id` (PK), `file_path` (UNIQUE), `file_hash` (SHA-256), `doc_type` (`pdf` / `markdown`), `project` (取自子資料夾名稱或檔名), `year`, `updated_at`, `indexed_at`
* **`parent_chunks` 資料表**（生成上下文來源）：
  * `parent_id` (PK), `doc_id` (FK), `section_path`, `page_start`, `page_end`, `chunk_index`, `content`, `token_count`

### 2. Qdrant Collection (`lab_chunks`)
* **Vectors**：
  * `dense`：1024 維 Cosine 距離（來自 `bge-m3`）
  * `sparse`：詞彙權重索引（來自 `bge-m3` Lexical Weights）
* **Payload**：
  * `child_id`, `doc_id`, `parent_id`, `file_name`, `file_path`, `doc_type`, `project`, `year`, `section_path`, `page_number`, `raw_text`, `contextual_text`

---

## 四、 NVIDIA GB10 硬體最佳化配置

NVIDIA GB10（Grace Blackwell）採用 **ARM64 (`aarch64`) CPU + Blackwell GPU（Compute Capability `sm_121`）**，並共享 **128 GB LPDDR5X 統一記憶體**（頻寬約 273 GB/s）。針對此硬體特性的最佳實務配置如下：

1. **相容性與環境建置**：
   * 確認所有二進位套件與容器皆為 **`aarch64` (ARM64)** 版本（`x86_64` 套件無法直接運行）。
   * 若使用 PyTorch / `Docling` / `vLLM` 的 CUDA 加速，需確保 CUDA 與 PyTorch 編譯目標包含 **`sm_121`**（建議使用 NVIDIA 官方支援 GB10 的容器或對應 wheel，Ollama 則可直接以 ARM64 原生安裝）。
2. **模型選型與推論速度甜蜜點**：
   * 受限於 LPDDR5X 頻寬特性，生成速度主要取決於每個 token 的**實際啟用參數量（Active Parameters）**。
   * **最推薦（兼顧速度與知識容量）**：使用 **MoE（Mixture of Experts）模型**（例如 `qwen3:30b-a3b`，總參數量 30B 但僅啟用約 3B）或 **14B–32B Dense 量化模型**（如 `qwen2.5:14b` / `32b`）。
   * 70B Dense 模型雖可裝入 128 GB 空間，但 token 生成速度會明顯偏慢，不建議作為日常即時問答主力。
3. **統一記憶體預算分配（避免與作業系統搶記憶體 OOM）**：
   * OS + Docling 解析快取 + Qdrant/SQLite：預留約 **20–30 GB**。
   * `bge-m3` + `bge-reranker-v2-m3` 常駐記憶體：約 **4–6 GB**。
   * 本地 LLM（含上下文 KV Cache）：控制在 **25–50 GB** 以內，並限制單次 Context 上限（如 `16k–32k tokens`），避免 KV Cache 膨脹引發系統記憶體不足；若改用 `vLLM`，需將 `--gpu-memory-utilization` 保守設定於 `0.70–0.75` 以下。

---

## 五、 實作步驟規劃

1. **Step 1 — 初始化專案與環境**：建立 `pyproject.toml`、`src/config.py` 與 `terminology.yaml`。
2. **Step 2 — 建置 Data Pipeline**：實作 `scanner.py` → `pdf_parser.py` / `md_parser.py` → `cleaner.py` → `chunker.py` → `embedder.py` → `pipeline.py`，先用幾份實驗室 PDF 與 Markdown 驗證入庫與切分品質。
3. **Step 3 — 建置 Retrieval & Generation**：實作 `query_analyzer.py` → `hybrid_search.py` → `reranker.py` → `context_builder.py` → `generator.py`。
4. **Step 4 — 建立介面與評估**：完成 `cli.py` 與 `app.py`（Streamlit），並建立小型黃金問答集跑通本地評估。
