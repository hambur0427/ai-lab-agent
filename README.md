# 實驗室全地端 RAG 系統 (Lab RAG)

> [新版管理後台、跨庫規劃與 GB10 測試紀錄](docs/governance_guide.md)


專為**實驗室個人知識庫（PDF 論文、實驗紀錄、SOP Markdown）**打造的全地端離線 RAG 系統，針對 **NVIDIA GB10（ARM64 / 128GB 統一記憶體）** 最佳化。

- 系統架構圖與最佳實務設計：[docs/lab_rag_architecture.md](./docs/lab_rag_architecture.md)
- 全地端個人版實作規格書：[docs/local_rag_spec.md](./docs/local_rag_spec.md)

---

## 核心特性

1. **增量同步與原子更新**：依 `SHA-256` 檔案雜湊偵測新增、修改、刪除；檔案修改時原子清除舊索引後重建。
2. **科學文件版面解析與清洗**：
   - PDF 預設使用 `Docling`（可切換 `PyMuPDF4LLM`），保留雙欄順序、Markdown 表格與頁碼。
   - 自動去除 PDF 重複頁首頁尾、修復英文跨行斷字，並保留化學式與物理單位。
3. **Parent-Child + Contextual Chunking**：
   - Child（350 tokens）附帶 `[文件 | 專案 | 章節 | 頁碼]` 上下文前綴做精準檢索；命中後回撈完整 Parent（1200 tokens）給 LLM。
   - 表格與程式碼區塊保留為不可切斷原子單位（超大表格自動重複表頭切分）。
4. **混合檢索 + Cross-Encoder 精排**：
   - `BAAI/bge-m3` 同時產出 **Dense 語意向量 + Sparse 關鍵字權重**，於本地 `Qdrant` 以 **RRF** 融合。
   - `BAAI/bge-reranker-v2-m3` 精排並套用信心閾值，低於閾值自動拒答防幻覺。

---

## 快速開始（NVIDIA GB10 / Linux ARM64）

### 1. 建立 Python 環境與安裝套件

> **GB10 注意事項**：請先確認已安裝支援 `aarch64` 與 `sm_121` 的 PyTorch CUDA 環境（例如於 NVIDIA GB10 官方映像或對應 CUDA wheel 環境中建立虛擬環境）。

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### 2. 準備本地 Ollama 模型

```bash
# GB10 推薦：MoE 模型（低啟用參數量、生成速度快）或 14B/32B Dense 量化模型
ollama pull qwen3:30b-a3b
# 備選：ollama pull qwen2.5:14b
```

如需調整模型或參數，請複製 `.env.example` 為 `.env` 後修改。

### 3. 放入實驗室檔案並建立索引

將您的 PDF 論文與 Markdown 筆記放入 `data/raw/`（建議依專案建立子資料夾，系統會自動將第一層子資料夾辨識為 `project` 標籤）：

```text
data/raw/
├── Catalyst_A/
│   ├── 2026_test_report.pdf
│   └── sop_sem.md
└── Literature/
    └── 2025_review.pdf
```

執行增量入庫：

```bash
python cli.py ingest
```

查看索引狀態：

```bash
python cli.py status
```

### 4. 建立管理者與使用者帳號（權限控管）

系統內建 **RBAC 登入權限控管**（`admin` 可上傳檔案／觸發 Embedding／管理帳號；`user` 僅能查詢與檢索）：

```bash
# 建立第一位管理者帳號（例如謝承翰）
python cli.py create-user admin --role admin

# 建立一般實驗室成員帳號（僅查詢權限）
python cli.py create-user member1 --role user

# 查看現有帳號清單
python cli.py list-users
```

### 5. 啟動服務窗口與串接 Open WebUI

啟動本專案的認證 API 服務：

```bash
python server.py
# 監聽 http://0.0.0.0:8000，互動式文件位於 http://192.168.0.53:8000/docs
```

**API 權限對照**：
| 端點 | 所需權限 | 用途 |
| :--- | :--- | :--- |
| `POST /auth/login` | 公開 | 帳號密碼登入取得 Bearer Token |
| `POST /v1/chat/completions`、`GET /v1/models` | `user` / `admin` / `LAB_RAG_API_KEY` | RAG 問答（支援 Open WebUI 掛載） |
| `POST /v1/retrieve`、`POST /v1/embeddings`、`GET /v1/documents` | `user` / `admin` / `LAB_RAG_API_KEY` | 純檢索原文、取得向量、查看文件清單 |
| `POST /v1/upload`、`POST /v1/ingest`、`DELETE /v1/documents/{doc_id}` | **僅限 `admin`** | 上傳檔案立即 Embedding、增量同步、刪除索引 |
| `GET/POST/PATCH /auth/users` | **僅限 `admin`** | 建立、停用或調整使用者權限 |

接著在您 GB10 的 **Open WebUI（`http://192.168.0.53:12000`）** 中掛載：
1. 在 `.env` 設定一組專供 Open WebUI 使用的唯讀查詢金鑰 `LAB_RAG_API_KEY`（此金鑰僅具 `user` 查詢權限，無法上傳或刪除知識庫）。
2. 進入 Open WebUI 的 **Admin Panel → Settings → Connections → OpenAI API**，新增連線：
   - **URL**：`http://192.168.0.53:8000/v1`
   - **API Key**：填入 `.env` 中的 `LAB_RAG_API_KEY`
3. 儲存後，於對話視窗模型選單即可選擇 `lab-rag` 或 `lab-rag/<專案資料夾名>`。

### 6. 其他使用方式（CLI / Streamlit 登入介面）

**指令列查詢**：
```bash
python cli.py query "如何申請 GPU Server 帳號？"
```

**本機網頁窗口（Streamlit，內建登入與角色畫面隔離）**：
```bash
streamlit run app.py
```

---

## 擴充實驗室專業術語

編輯 [terminology.yaml](./terminology.yaml) 加入您實驗室常用的材料代號、儀器縮寫與中英文對照，查詢時系統會自動進行雙語擴展檢索。
