"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import { RefreshCw, Trash2, Upload, UserPlus } from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { Navbar } from "@/components/Navbar";
import { apiFetch, DocumentRecord, HealthStats, UserRecord } from "@/lib/api";

interface AgentMailRecord {
  mail_id: string;
  from_agent: string;
  to_agent: string;
  target_user: string | null;
  subject: string;
  transport: string;
  created_at: string;
}

export default function AdminPage() {
  const { user, loading, logout } = useAuth();
  const [stats, setStats] = useState<HealthStats | null>(null);
  const [docs, setDocs] = useState<DocumentRecord[]>([]);
  const [users, setUsers] = useState<UserRecord[]>([]);
  const [agentMails, setAgentMails] = useState<AgentMailRecord[]>([]);
  const [smtpInfo, setSmtpInfo] = useState<{ running: boolean; address: string } | null>(null);
  const [alert, setAlert] = useState<{ msg: string; error?: boolean } | null>(null);

  const [uploadProject, setUploadProject] = useState("lab_guides");
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [syncing, setSyncing] = useState(false);

  const [newUsername, setNewUsername] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [newRole, setNewRole] = useState<"user" | "admin">("user");

  const notify = (msg: string, error = false) => {
    setAlert({ msg, error });
    setTimeout(() => setAlert(null), 6000);
  };

  const loadAll = useCallback(async () => {
    try {
      const [hRes, dRes, uRes, mRes] = await Promise.all([
        apiFetch("/health"),
        apiFetch("/v1/documents"),
        apiFetch("/auth/users"),
        apiFetch("/v1/agent-mails?limit=30"),
      ]);
      if (hRes.status === 401 || dRes.status === 401 || uRes.status === 401) {
        logout();
        return;
      }
      if (hRes.ok) setStats(await hRes.json());
      if (dRes.ok) {
        const d = await dRes.json();
        setDocs(d.documents || []);
      }
      if (uRes.ok) {
        const u = await uRes.json();
        setUsers(u.users || []);
      }
      if (mRes.ok) {
        const m = await mRes.json();
        setAgentMails(m.mails || []);
        setSmtpInfo({ running: Boolean(m.smtp_running), address: m.smtp_address || "" });
      }
    } catch (err) {
      notify(`載入失敗：${err instanceof Error ? err.message : String(err)}`, true);
    }
  }, [logout]);

  useEffect(() => {
    if (user?.role === "admin") {
      loadAll();
    }
  }, [user, loadAll]);

  const handleUpload = async (e: FormEvent) => {
    e.preventDefault();
    if (!uploadFile) return;
    setUploading(true);
    try {
      const fd = new FormData();
      fd.append("file", uploadFile);
      fd.append("project", uploadProject.trim() || "general");
      const res = await apiFetch("/v1/upload", { method: "POST", body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "上傳失敗");
      setUploadFile(null);
      notify(
        `入庫成功：${data.saved_path}（新增 ${data.added}、更新 ${data.modified}、建立 ${data.child_chunks_created} 個檢索區塊）`
      );
      await loadAll();
    } catch (err) {
      notify(`上傳失敗：${err instanceof Error ? err.message : String(err)}`, true);
    } finally {
      setUploading(false);
    }
  };

  const handleSync = async () => {
    setSyncing(true);
    try {
      const res = await apiFetch("/v1/ingest", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ force: false }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "同步失敗");
      notify(
        `增量同步完成：新增 ${data.added}、更新 ${data.modified}、刪除 ${data.deleted}、未變更 ${data.unchanged}`
      );
      await loadAll();
    } catch (err) {
      notify(`同步失敗：${err instanceof Error ? err.message : String(err)}`, true);
    } finally {
      setSyncing(false);
    }
  };

  const handleDeleteDoc = async (doc: DocumentRecord) => {
    if (!window.confirm(`確定要刪除「${doc.file_name}」的向量索引嗎？（原始檔仍會保留）`)) {
      return;
    }
    try {
      const res = await apiFetch(`/v1/documents/${encodeURIComponent(doc.doc_id)}`, {
        method: "DELETE",
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "刪除失敗");
      notify(`已刪除索引：${doc.file_name}`);
      await loadAll();
    } catch (err) {
      notify(`刪除失敗：${err instanceof Error ? err.message : String(err)}`, true);
    }
  };

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const res = await apiFetch("/auth/users", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          username: newUsername.trim(),
          password: newPassword,
          role: newRole,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "建立失敗");
      setNewUsername("");
      setNewPassword("");
      notify(`已建立帳號：${data.username}（${data.role}）`);
      await loadAll();
    } catch (err) {
      notify(`建立帳號失敗：${err instanceof Error ? err.message : String(err)}`, true);
    }
  };

  const handleUpdateUser = async (
    username: string,
    payload: { is_active?: boolean; role?: "admin" | "user" }
  ) => {
    try {
      const res = await apiFetch(`/auth/users/${encodeURIComponent(username)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "更新失敗");
      notify(`已更新帳號：${username}`);
      await loadAll();
    } catch (err) {
      notify(`更新失敗：${err instanceof Error ? err.message : String(err)}`, true);
    }
  };

  if (loading || !user || user.role !== "admin") {
    return (
      <div className="min-h-screen flex items-center justify-center text-[#8a8279] text-xs">
        載入中...
      </div>
    );
  }

  return (
    <div className="min-h-screen flex flex-col bg-[#faf8f5]">
      <Navbar />

      <main className="flex-1 max-w-4xl w-full mx-auto px-6 py-8 space-y-6">
        {/* Stats */}
        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3.5">
          {[
            { label: "已索引文件", value: stats?.documents ?? "-" },
            { label: "Parent Chunks", value: stats?.parent_chunks ?? "-" },
            { label: "Child Vectors", value: stats?.child_vectors ?? "-" },
          ].map((item) => (
            <div
              key={item.label}
              className="rounded-2xl bg-white border border-[#e6e0d6] px-5 py-4 shadow-2xs"
            >
              <div className="text-xs text-[#8a8279]">{item.label}</div>
              <div className="text-2xl font-semibold text-[#24211e] mt-1 tabular-nums">
                {item.value}
              </div>
            </div>
          ))}
        </div>

        {alert && (
          <div
            className={`px-4 py-3 rounded-xl text-xs border ${
              alert.error
                ? "bg-red-50 border-red-200 text-red-700"
                : "bg-emerald-50 border-emerald-200 text-emerald-800"
            }`}
          >
            {alert.msg}
          </div>
        )}

        {/* Upload & Sync */}
        <section className="rounded-2xl bg-white border border-[#e6e0d6] p-5 space-y-4 shadow-2xs">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <h2 className="text-sm font-semibold text-[#24211e]">知識庫上傳與同步</h2>
            <button
              onClick={handleSync}
              disabled={syncing}
              className="flex items-center gap-1.5 rounded-xl bg-[#f3efe9] hover:bg-[#eae3d9] border border-[#e2dbd0] px-3 py-1.5 text-xs text-[#3d3833] disabled:opacity-40 transition cursor-pointer"
            >
              <RefreshCw className={`w-3.5 h-3.5 ${syncing ? "animate-spin" : ""}`} />
              <span>{syncing ? "同步中..." : "增量同步 data/raw/"}</span>
            </button>
          </div>

          <form onSubmit={handleUpload} className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end">
            <div className="md:col-span-3">
              <label className="block text-xs text-[#766f67] mb-1.5">專案資料夾</label>
              <input
                type="text"
                required
                value={uploadProject}
                onChange={(e) => setUploadProject(e.target.value)}
                className="w-full rounded-xl bg-[#faf8f5] border border-[#dfd8cd] px-3 py-2 text-xs text-[#24211e] focus:outline-none focus:border-[#c86442]"
              />
            </div>
            <div className="md:col-span-6">
              <label className="block text-xs text-[#766f67] mb-1.5">
                檔案（.pdf / .md）
              </label>
              <input
                type="file"
                required
                accept=".pdf,.md,.markdown"
                onChange={(e) => setUploadFile(e.target.files?.[0] || null)}
                className="w-full rounded-xl bg-[#faf8f5] border border-[#dfd8cd] px-3 py-1.5 text-xs text-[#47413c] file:mr-3 file:rounded-lg file:border-0 file:bg-[#efeae2] file:px-2.5 file:py-1 file:text-xs file:text-[#24211e]"
              />
            </div>
            <div className="md:col-span-3">
              <button
                type="submit"
                disabled={uploading || !uploadFile}
                className="w-full flex items-center justify-center gap-1.5 rounded-xl bg-[#c86442] hover:bg-[#b25435] disabled:opacity-40 py-2 text-xs font-medium text-white transition cursor-pointer"
              >
                <Upload className="w-3.5 h-3.5" />
                <span>{uploading ? "入庫中..." : "上傳並入庫"}</span>
              </button>
            </div>
          </form>
        </section>

        {/* Document List */}
        <section className="rounded-2xl bg-white border border-[#e6e0d6] p-5 shadow-2xs">
          <div className="flex items-center justify-between mb-3">
            <h2 className="text-sm font-semibold text-[#24211e]">已入庫文件</h2>
            <button
              onClick={loadAll}
              className="rounded-lg bg-[#f3efe9] hover:bg-[#eae3d9] px-2.5 py-1 text-xs text-[#3d3833] transition cursor-pointer"
            >
              重新整理
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-[#e6e0d6] text-[#8a8279] text-left">
                  <th className="py-2.5 px-3 font-medium">檔名</th>
                  <th className="py-2.5 px-3 font-medium">專案</th>
                  <th className="py-2.5 px-3 font-medium">類型</th>
                  <th className="py-2.5 px-3 font-medium">年份</th>
                  <th className="py-2.5 px-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {docs.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-6 text-center text-[#999087]">
                      尚無已索引文件
                    </td>
                  </tr>
                ) : (
                  docs.map((doc) => (
                    <tr key={doc.doc_id} className="border-b border-[#f0ebe3] last:border-0">
                      <td className="py-3 px-3 font-mono text-[#24211e]">{doc.file_name}</td>
                      <td className="py-3 px-3 text-[#6b635b]">{doc.project}</td>
                      <td className="py-3 px-3 text-[#6b635b]">{doc.doc_type}</td>
                      <td className="py-3 px-3 text-[#8a8279]">{doc.year ?? "-"}</td>
                      <td className="py-3 px-3 text-right">
                        <button
                          onClick={() => handleDeleteDoc(doc)}
                          className="inline-flex items-center gap-1 rounded-lg hover:bg-red-50 px-2 py-1 text-[#8a8279] hover:text-red-600 transition cursor-pointer"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          <span>刪除</span>
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>

        {/* User Management */}
        <section className="rounded-2xl bg-white border border-[#e6e0d6] p-5 space-y-4 shadow-2xs">
          <h2 className="text-sm font-semibold text-[#24211e]">帳號與權限管理</h2>

          <form
            onSubmit={handleCreateUser}
            className="grid grid-cols-1 md:grid-cols-12 gap-3 items-end"
          >
            <div className="md:col-span-4">
              <label className="block text-xs text-[#766f67] mb-1.5">新帳號</label>
              <input
                type="text"
                required
                value={newUsername}
                onChange={(e) => setNewUsername(e.target.value)}
                placeholder="例如：member1"
                className="w-full rounded-xl bg-[#faf8f5] border border-[#dfd8cd] px-3 py-2 text-xs text-[#24211e] focus:outline-none focus:border-[#c86442]"
              />
            </div>
            <div className="md:col-span-4">
              <label className="block text-xs text-[#766f67] mb-1.5">密碼（至少 6 碼）</label>
              <input
                type="password"
                required
                minLength={6}
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="••••••"
                className="w-full rounded-xl bg-[#faf8f5] border border-[#dfd8cd] px-3 py-2 text-xs text-[#24211e] focus:outline-none focus:border-[#c86442]"
              />
            </div>
            <div className="md:col-span-2">
              <label className="block text-xs text-[#766f67] mb-1.5">角色</label>
              <select
                value={newRole}
                onChange={(e) => setNewRole(e.target.value as "user" | "admin")}
                className="w-full rounded-xl bg-[#faf8f5] border border-[#dfd8cd] px-3 py-2 text-xs text-[#24211e] focus:outline-none focus:border-[#c86442]"
              >
                <option value="user">user</option>
                <option value="admin">admin</option>
              </select>
            </div>
            <div className="md:col-span-2">
              <button
                type="submit"
                className="w-full flex items-center justify-center gap-1.5 rounded-xl bg-[#c86442] hover:bg-[#b25435] py-2 text-xs font-medium text-white transition cursor-pointer"
              >
                <UserPlus className="w-3.5 h-3.5" />
                <span>建立</span>
              </button>
            </div>
          </form>

          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-[#e6e0d6] text-[#8a8279] text-left">
                  <th className="py-2.5 px-3 font-medium">帳號</th>
                  <th className="py-2.5 px-3 font-medium">AI 信箱</th>
                  <th className="py-2.5 px-3 font-medium">角色</th>
                  <th className="py-2.5 px-3 font-medium">狀態</th>
                  <th className="py-2.5 px-3 font-medium">最後登入</th>
                  <th className="py-2.5 px-3 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody>
                {users.map((u) => {
                  const isSelf = u.username === user.username;
                  return (
                    <tr key={u.username} className="border-b border-[#f0ebe3] last:border-0">
                      <td className="py-3 px-3 font-mono text-[#24211e]">{u.username}</td>
                      <td className="py-3 px-3 font-mono text-[#a34c2e]">
                        {u.agent_email || `${u.username}@agent.prlab.io`}
                      </td>
                      <td className="py-3 px-3">
                        <span className="px-2 py-0.5 rounded-full text-[11px] bg-[#f3efe9] text-[#5e5750]">
                          {u.role}
                        </span>
                      </td>
                      <td className="py-3 px-3">
                        <span
                          className={`px-2 py-0.5 rounded-full text-[11px] ${
                            u.is_active
                              ? "bg-emerald-50 text-emerald-700"
                              : "bg-red-50 text-red-700"
                          }`}
                        >
                          {u.is_active ? "啟用" : "停用"}
                        </span>
                      </td>
                      <td className="py-3 px-3 text-[#8a8279]">
                        {u.last_login_at ? u.last_login_at.slice(0, 19).replace("T", " ") : "-"}
                      </td>
                      <td className="py-3 px-3 text-right space-x-1.5">
                        {isSelf ? (
                          <span className="text-[#999087]">目前帳號</span>
                        ) : (
                          <>
                            <button
                              onClick={() =>
                                handleUpdateUser(u.username, { is_active: !u.is_active })
                              }
                              className="rounded-lg bg-[#f3efe9] hover:bg-[#eae3d9] px-2.5 py-1 text-[#3d3833] transition cursor-pointer"
                            >
                              {u.is_active ? "停用" : "啟用"}
                            </button>
                            <button
                              onClick={() =>
                                handleUpdateUser(u.username, {
                                  role: u.role === "admin" ? "user" : "admin",
                                })
                              }
                              className="rounded-lg bg-[#f3efe9] hover:bg-[#eae3d9] px-2.5 py-1 text-[#3d3833] transition cursor-pointer"
                            >
                              切換角色
                            </button>
                          </>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>

        {/* Internal AI Mail Server Log */}
        <section className="rounded-2xl bg-white border border-[#e6e0d6] p-5 shadow-2xs">
          <div className="flex items-center justify-between mb-3 flex-wrap gap-2">
            <div className="flex items-center gap-2.5">
              <h2 className="text-sm font-semibold text-[#24211e]">AI 內部郵件伺服器往來紀錄</h2>
              {smtpInfo && (
                <span
                  className={`px-2 py-0.5 rounded-full text-[11px] ${
                    smtpInfo.running
                      ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                      : "bg-amber-50 text-amber-800 border border-amber-200"
                  }`}
                >
                  {smtpInfo.running
                    ? `SMTP 運行中 (${smtpInfo.address})`
                    : "SMTP 未安裝 aiosmtpd（直寫模式）"}
                </span>
              )}
            </div>
            <button
              onClick={loadAll}
              className="rounded-lg bg-[#f3efe9] hover:bg-[#eae3d9] px-2.5 py-1 text-xs text-[#3d3833] transition cursor-pointer"
            >
              重新整理
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="border-b border-[#e6e0d6] text-[#8a8279] text-left">
                  <th className="py-2.5 px-3 font-medium">寄件 AI</th>
                  <th className="py-2.5 px-3 font-medium">收件 AI</th>
                  <th className="py-2.5 px-3 font-medium">目標使用者</th>
                  <th className="py-2.5 px-3 font-medium">主旨</th>
                  <th className="py-2.5 px-3 font-medium">通道</th>
                  <th className="py-2.5 px-3 font-medium">時間</th>
                </tr>
              </thead>
              <tbody>
                {agentMails.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-6 text-center text-[#999087]">
                      尚無內部 AI 郵件紀錄
                    </td>
                  </tr>
                ) : (
                  agentMails.map((m) => (
                    <tr key={m.mail_id} className="border-b border-[#f0ebe3] last:border-0">
                      <td className="py-2.5 px-3 font-mono text-[#3d3833]">{m.from_agent}</td>
                      <td className="py-2.5 px-3 font-mono text-[#3d3833]">{m.to_agent}</td>
                      <td className="py-2.5 px-3 font-mono text-[#6b635b]">
                        {m.target_user || "-"}
                      </td>
                      <td className="py-2.5 px-3 text-[#24211e]">{m.subject}</td>
                      <td className="py-2.5 px-3 text-[#6b635b]">{m.transport}</td>
                      <td className="py-2.5 px-3 text-[#8a8279]">
                        {m.created_at.slice(0, 19).replace("T", " ")}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </section>
      </main>
    </div>
  );
}
