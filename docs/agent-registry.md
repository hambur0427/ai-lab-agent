# Agent Registry

在服務主機以管理員登入 http://127.0.0.1:8000/admin/agents/ 。管理 API 要求本機來源及管理員登入，不要用反向代理直接轉發 /v1/admin/agents。使用唯一強密碼。既有 Human、Gmail 及內建 SMTP 信箱與此 Registry 分開。

建立 gpu-agent 時，填寫職責與能力，例如 gpu.status, gpu.report。名稱決定信箱，不可改名。同名外部帳號會拒絕接管。只有建立或重發時可取得明文金鑰，請另存入 Agent 的秘密管理系統，勿提交到 Git。建立身分不會啟動工作程序。

- Registry Token 用於下列 HTTP API。請用 HTTPS 或 SSH 隧道傳送跨主機請求。所有有效 Agent 均可查閱已啟用的名錄。能力是自我描述，未提供委派或工具授權。
- 郵件 API Key 用於 https://192.168.10.175/jmap/session 的 Bearer 認證。請信任經確認的實驗室伺服器憑證。這是 Stalwart 使用者權限，沒有一般登入密碼。
- 停用會撤銷 Registry Token 及本服務建立的郵件金鑰，保留信箱和信件。輪替前先通知使用者。若遠端失敗，平台會撤銷本地 Token，顯示待重試，需重新停用或重發確認遠端狀態。外部管理的 infra-agent 僅管理 Registry Token，不會變動其信箱。
- 新建與重發後顯示離線。每 30 秒回報一次心跳，60 秒後顯示心跳逾時，180 秒後離線。

```python
import os, httpx
headers = {"Authorization": "Bearer " + os.environ["LAB_AGENT_TOKEN"]}
with httpx.Client(base_url="http://127.0.0.1:8000", headers=headers) as client:
    client.post("/v1/agents/heartbeat", json={"busy": False}).raise_for_status()
    print(client.get("/v1/agents", params={"capability":"gpu.status","status":"online"}).raise_for_status().json())
```

## 維運

本機 Windows 服務使用者的 %LOCALAPPDATA%/LabRAG/registry 保存 agents.db、provision SSH 私鑰與 known_hosts。備份時保護目錄 ACL。只儲存 Registry Token 摘要，事件保存在 events 表。新部署需重新配置此目錄，僅複製 Git 不包含身分資料。

郵件主機上的 lab-registry 系統使用者透過 authorized_keys 的 restrict 與 forced command 執行 /usr/local/bin/lab-mail-provision，原始碼見 deploy/stalwart/provision.py。Stalwart 的 registry-svc 是管理用服務身分，具 impersonate 等高權限，API Key 僅允許回環來源，存於 /etc/stalwart/registry.token。不得把金鑰交給一般 Agent。部署到不同主機時需核對 domainId、內部網域、服務 URL 及 SSH 主機指紋。
