"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import {
  Bell,
  CheckCircle2,
  HelpCircle,
  Mail,
  Plug,
  Plus,
  RefreshCw,
  Sliders,
  Trash2,
  User,
  X,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { apiFetch } from "@/lib/api";

export type SettingsTab = "connectors" | "rules" | "personalization" | "profile" | "help";

interface GmailStatus {
  configured: boolean;
  connected: boolean;
  email: string | null;
  last_error?: string | null;
}

interface NotificationRule {
  rule_id: string;
  rule_type: string;
  name: string;
  enabled: boolean;
  interval_minutes: number;
  config: Record<string, unknown>;
  last_run_at?: string | null;
}

interface SettingsModalProps {
  open: boolean;
  initialTab?: SettingsTab;
  onClose: () => void;
  onMainUpdated?: () => void;
}

const TABS: { id: SettingsTab; label: string; icon: typeof Plug }[] = [
  { id: "connectors", label: "Connectors", icon: Plug },
  { id: "rules", label: "提醒與規則", icon: Bell },
  { id: "personalization", label: "個人化", icon: Sliders },
  { id: "profile", label: "個人檔案", icon: User },
  { id: "help", label: "說明", icon: HelpCircle },
];

export function SettingsModal({
  open,
  initialTab = "connectors",
  onClose,
  onMainUpdated,
}: SettingsModalProps) {
  const { user } = useAuth();
  const [tab, setTab] = useState<SettingsTab>(initialTab);
  const [gmail, setGmail] = useState<GmailStatus | null>(null);
  const [rules, setRules] = useState<NotificationRule[]>([]);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<{ text: string; ok: boolean } | null>(null);

  const [newRuleName, setNewRuleName] = useState("");
  const [newRuleQuery, setNewRuleQuery] = useState("");
  const [newRuleInterval, setNewRuleInterval] = useState(30);

  const loadStatus = useCallback(async () => {
    try {
      const [gRes, rRes] = await Promise.all([
        apiFetch("/integrations/gmail/status"),
        apiFetch("/v1/rules"),
      ]);
      if (gRes.ok) setGmail(await gRes.json());
      if (rRes.ok) {
        const data = await rRes.json();
        setRules(data.rules || []);
      }
    } catch {
      // Ignore transient errors
    }
  }, []);

  useEffect(() => {
    if (open) {
      setTab(initialTab);
      setFeedback(null);
      loadStatus();
    }
  }, [open, initialTab, loadStatus]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const handleConnect = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiFetch("/integrations/gmail/connect");
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setFeedback({ text: data.detail || "無法啟動 Google 授權。", ok: false });
        return;
      }
      if (data.auth_url) window.location.href = data.auth_url;
    } finally {
      setBusy(false);
    }
  };

  const handleDisconnect = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiFetch("/integrations/gmail/disconnect", { method: "DELETE" });
      if (res.ok) {
        await loadStatus();
        setFeedback({ text: "已中斷 Gmail 連線。", ok: true });
      }
    } finally {
      setBusy(false);
    }
  };

  const handleTest = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiFetch("/integrations/gmail/test");
      const data = await res.json().catch(() => ({}));
      if (data.ok) {
        await loadStatus();
        setFeedback({
          text: `連線正常！帳號：${data.email}（可讀取最新信件 ${data.sample_count} 封）`,
          ok: true,
        });
      } else {
        setFeedback({
          text: `${data.error || "測試失敗"}${data.hint ? ` — ${data.hint}` : ""}`,
          ok: false,
        });
      }
    } finally {
      setBusy(false);
    }
  };

  const handleToggleRule = async (rule: NotificationRule) => {
    setBusy(true);
    try {
      const res = await apiFetch(`/v1/rules/${encodeURIComponent(rule.rule_id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ enabled: !rule.enabled }),
      });
      if (res.ok) await loadStatus();
    } finally {
      setBusy(false);
    }
  };

  const handleIntervalChange = async (rule: NotificationRule, minutes: number) => {
    const safeMin = Math.max(5, Math.min(1440, minutes));
    setBusy(true);
    try {
      const res = await apiFetch(`/v1/rules/${encodeURIComponent(rule.rule_id)}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ interval_minutes: safeMin }),
      });
      if (res.ok) {
        await loadStatus();
        setFeedback({ text: `已將「${rule.name}」巡檢頻率更新為每 ${safeMin} 分鐘`, ok: true });
      }
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteRule = async (rule: NotificationRule) => {
    setBusy(true);
    try {
      const res = await apiFetch(`/v1/rules/${encodeURIComponent(rule.rule_id)}`, {
        method: "DELETE",
      });
      if (res.ok) {
        await loadStatus();
        setFeedback({ text: `已刪除規則「${rule.name}」`, ok: true });
      }
    } finally {
      setBusy(false);
    }
  };

  const handleCreateRule = async (e: FormEvent) => {
    e.preventDefault();
    if (!newRuleName.trim() || !newRuleQuery.trim()) return;
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiFetch("/v1/rules", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: newRuleName.trim(),
          rule_type: "gmail_keyword",
          interval_minutes: newRuleInterval,
          enabled: true,
          config: { query: newRuleQuery.trim(), max_results: 5 },
        }),
      });
      if (res.ok) {
        setNewRuleName("");
        setNewRuleQuery("");
        await loadStatus();
        setFeedback({ text: "已新增自訂提醒規則！", ok: true });
      }
    } finally {
      setBusy(false);
    }
  };

  const handleCheckNow = async () => {
    setBusy(true);
    setFeedback(null);
    try {
      const res = await apiFetch("/v1/main/check-now", { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (res.ok) {
        setFeedback({
          text: `巡檢完成：已檢查 ${data.checked_rules ?? 0} 條規則，推送 ${data.notified_items ?? 0} 筆提醒至 Main 聊天室。`,
          ok: true,
        });
        onMainUpdated?.();
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 bg-[#1f1c19]/35 backdrop-blur-xs flex items-center justify-center p-4"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl rounded-2xl bg-[#faf8f5] border border-[#e2dbd0] shadow-2xl overflow-hidden max-h-[84vh] flex flex-col"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 py-3.5 border-b border-[#e6e0d6] bg-white flex items-center justify-between shrink-0">
          <span className="text-sm font-semibold text-[#24211e]">設定</span>
          <button
            onClick={onClose}
            className="text-[#8a8279] hover:text-[#24211e] p-1 rounded-lg hover:bg-[#f3efe9] transition cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex-1 flex min-h-0 flex-col sm:flex-row">
          {/* Left Settings Navigation */}
          <nav className="w-full sm:w-44 shrink-0 border-b sm:border-b-0 sm:border-r border-[#e6e0d6] bg-[#f3efe9]/70 p-2.5 flex sm:flex-col gap-1 overflow-x-auto">
            {TABS.map(({ id, label, icon: Icon }) => {
              const active = tab === id;
              return (
                <button
                  key={id}
                  onClick={() => {
                    setTab(id);
                    setFeedback(null);
                  }}
                  className={`flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-medium whitespace-nowrap transition cursor-pointer ${
                    active
                      ? "bg-white text-[#24211e] shadow-2xs border border-[#e6e0d6]"
                      : "text-[#6b635b] hover:text-[#24211e] hover:bg-white/60"
                  }`}
                >
                  <Icon className={`w-3.5 h-3.5 ${active ? "text-[#c86442]" : "opacity-70"}`} />
                  <span>{label}</span>
                </button>
              );
            })}
          </nav>

          {/* Right Content Pane */}
          <div className="flex-1 p-5 space-y-4 overflow-y-auto">
            {feedback && (
              <div
                className={`rounded-xl px-3.5 py-2.5 text-xs border break-words ${
                  feedback.ok
                    ? "bg-emerald-50 border-emerald-200 text-emerald-800"
                    : "bg-red-50 border-red-200 text-red-700"
                }`}
              >
                {feedback.text}
              </div>
            )}

            {tab === "connectors" && (
              <>
                <div className="text-xs text-[#766f67]">
                  連接外部服務後，實驗室小助手可在對話中即時查詢與操作資料。
                </div>

                <div className="rounded-xl bg-white border border-[#e6e0d6] p-4 space-y-3 shadow-2xs">
                  <div className="flex items-start gap-3">
                    <div className="w-9 h-9 rounded-xl bg-[#f7e8e1] border border-[#ebc9b8] flex items-center justify-center shrink-0">
                      <Mail className="w-4 h-4 text-[#c86442]" />
                    </div>
                    <div>
                      <div className="flex items-center gap-2">
                        <span className="text-sm font-medium text-[#24211e]">Gmail</span>
                        {gmail?.connected && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-emerald-50 text-emerald-700 border border-emerald-200">
                            <CheckCircle2 className="w-3 h-3" />
                            已連接
                          </span>
                        )}
                      </div>
                      <p className="text-xs text-[#766f67] mt-0.5">
                        讀寫授權（gmail.readonly + gmail.compose），可於對話中查信、建立草稿與確認後寄信。
                      </p>
                      {gmail?.connected && gmail.email && (
                        <p className="text-xs font-mono text-[#3d3833] mt-1.5">{gmail.email}</p>
                      )}
                    </div>
                  </div>

                  {gmail?.last_error && (
                    <div className="rounded-lg bg-amber-50 border border-amber-200 px-3 py-2 text-xs text-amber-800 break-words">
                      偵測到 API 錯誤：{gmail.last_error}
                    </div>
                  )}

                  <div className="flex items-center justify-end gap-2 pt-1 flex-wrap">
                    {gmail?.connected ? (
                      <>
                        <button
                          onClick={handleTest}
                          disabled={busy}
                          className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs bg-[#f3efe9] hover:bg-[#eae3d9] text-[#3d3833] border border-[#e2dbd0] disabled:opacity-40 transition cursor-pointer"
                        >
                          <RefreshCw className={`w-3.5 h-3.5 ${busy ? "animate-spin" : ""}`} />
                          <span>測試連線</span>
                        </button>
                        <button
                          onClick={handleConnect}
                          disabled={busy}
                          className="px-3 py-1.5 rounded-lg text-xs bg-[#f3efe9] hover:bg-[#eae3d9] text-[#3d3833] border border-[#e2dbd0] disabled:opacity-40 transition cursor-pointer"
                        >
                          重新授權
                        </button>
                        <button
                          onClick={handleDisconnect}
                          disabled={busy}
                          className="px-3 py-1.5 rounded-lg text-xs bg-red-50 hover:bg-red-100 text-red-700 border border-red-200 disabled:opacity-40 transition cursor-pointer"
                        >
                          中斷連線
                        </button>
                      </>
                    ) : (
                      <button
                        onClick={handleConnect}
                        disabled={busy}
                        className="px-3.5 py-1.5 rounded-lg text-xs font-medium bg-[#c86442] hover:bg-[#b25435] text-white disabled:opacity-40 transition cursor-pointer"
                      >
                        {busy ? "導向中..." : "連接 Gmail"}
                      </button>
                    )}
                  </div>
                </div>
              </>
            )}

            {tab === "rules" && (
              <>
                <div className="flex items-center justify-between gap-2">
                  <p className="text-xs text-[#766f67]">
                    可手動調整，也可直接在對話中請小助手幫您新增或修改規則。
                  </p>
                  <button
                    onClick={handleCheckNow}
                    disabled={busy}
                    className="shrink-0 flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs bg-white hover:bg-[#f3efe9] text-[#3d3833] border border-[#dfd8cd] disabled:opacity-40 transition cursor-pointer"
                  >
                    <RefreshCw className={`w-3.5 h-3.5 ${busy ? "animate-spin" : ""}`} />
                    <span>立即巡檢</span>
                  </button>
                </div>

                <div className="space-y-2.5">
                  {rules.map((r) => {
                    const isPeriodic =
                      r.rule_type === "gmail_digest" || r.rule_type === "gmail_keyword";
                    const isCustom = r.rule_type === "gmail_keyword";
                    const queryStr = typeof r.config?.query === "string" ? r.config.query : "";
                    return (
                      <div
                        key={r.rule_id}
                        className="rounded-xl bg-white border border-[#e6e0d6] p-3.5 flex items-center justify-between gap-3"
                      >
                        <div className="min-w-0">
                          <div className="text-xs font-medium text-[#24211e]">{r.name}</div>
                          <div className="text-[11px] text-[#8a8279] mt-0.5 flex flex-wrap gap-2">
                            <span>類型：{r.rule_type}</span>
                            {queryStr && <span>條件：{queryStr}</span>}
                          </div>
                        </div>

                        <div className="flex items-center gap-2 shrink-0">
                          {isPeriodic && (
                            <select
                              value={r.interval_minutes}
                              onChange={(e) => handleIntervalChange(r, Number(e.target.value))}
                              disabled={busy}
                              className="rounded-lg bg-[#faf8f5] border border-[#dfd8cd] px-2 py-1 text-[11px] text-[#3d3833] focus:outline-none"
                            >
                              {[10, 15, 30, 60, 120].map((m) => (
                                <option key={m} value={m}>
                                  每 {m} 分
                                </option>
                              ))}
                            </select>
                          )}
                          <button
                            onClick={() => handleToggleRule(r)}
                            disabled={busy}
                            className={`px-2.5 py-1 rounded-lg text-[11px] border transition cursor-pointer ${
                              r.enabled
                                ? "bg-emerald-50 border-emerald-200 text-emerald-700"
                                : "bg-[#f3efe9] border-[#e2dbd0] text-[#766f67]"
                            }`}
                          >
                            {r.enabled ? "已啟用" : "已停用"}
                          </button>
                          {isCustom && (
                            <button
                              onClick={() => handleDeleteRule(r)}
                              disabled={busy}
                              title="刪除規則"
                              className="p-1 rounded-lg text-[#8a8279] hover:text-red-600 hover:bg-red-50 transition cursor-pointer"
                            >
                              <Trash2 className="w-3.5 h-3.5" />
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>

                <form
                  onSubmit={handleCreateRule}
                  className="rounded-xl bg-white border border-[#e6e0d6] p-3.5 space-y-2.5"
                >
                  <div className="text-xs font-medium text-[#3d3833]">新增自訂 Gmail 關鍵字提醒</div>
                  <div className="grid grid-cols-1 sm:grid-cols-12 gap-2">
                    <input
                      type="text"
                      required
                      value={newRuleName}
                      onChange={(e) => setNewRuleName(e.target.value)}
                      placeholder="規則名稱（如：會議通知）"
                      className="sm:col-span-4 rounded-lg bg-[#faf8f5] border border-[#dfd8cd] px-2.5 py-1.5 text-xs text-[#24211e] focus:outline-none focus:border-[#c86442]"
                    />
                    <input
                      type="text"
                      required
                      value={newRuleQuery}
                      onChange={(e) => setNewRuleQuery(e.target.value)}
                      placeholder="關鍵字（如：會議 OR deadline）"
                      className="sm:col-span-5 rounded-lg bg-[#faf8f5] border border-[#dfd8cd] px-2.5 py-1.5 text-xs text-[#24211e] focus:outline-none focus:border-[#c86442]"
                    />
                    <select
                      value={newRuleInterval}
                      onChange={(e) => setNewRuleInterval(Number(e.target.value))}
                      className="sm:col-span-3 rounded-lg bg-[#faf8f5] border border-[#dfd8cd] px-2 py-1.5 text-xs text-[#3d3833] focus:outline-none"
                    >
                      {[15, 30, 60, 120].map((m) => (
                        <option key={m} value={m}>
                          每 {m} 分
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="flex justify-end">
                    <button
                      type="submit"
                      disabled={busy}
                      className="flex items-center gap-1 px-3 py-1.5 rounded-lg text-xs font-medium bg-[#c86442] hover:bg-[#b25435] text-white disabled:opacity-40 transition cursor-pointer"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      <span>新增規則</span>
                    </button>
                  </div>
                </form>
              </>
            )}

            {tab === "personalization" && (
              <div className="rounded-xl bg-white border border-[#e6e0d6] p-4 space-y-2">
                <div className="text-sm font-medium text-[#24211e]">個人化偏好</div>
                <p className="text-xs text-[#766f67] leading-relaxed">
                  目前使用「暖象牙極簡淺色」主題。之後可於此擴充自訂小助手語氣、常用快捷提問與介面風格切換。
                </p>
              </div>
            )}

            {tab === "profile" && (
              <div className="rounded-xl bg-white border border-[#e6e0d6] p-4 space-y-3 text-xs">
                <div className="text-sm font-medium text-[#24211e]">個人檔案</div>
                <div className="grid grid-cols-3 gap-y-2 text-[#6b635b]">
                  <span className="text-[#8a8279]">登入帳號</span>
                  <span className="col-span-2 font-mono text-[#24211e]">{user?.username}</span>
                  <span className="text-[#8a8279]">AI 內部信箱</span>
                  <span className="col-span-2 font-mono text-[#c86442]">
                    {user?.agent_email || `${user?.username}@agent.prlab.io`}
                  </span>
                  <span className="text-[#8a8279]">系統角色</span>
                  <span className="col-span-2">{user?.role}</span>
                  <span className="text-[#8a8279]">已連結 Gmail</span>
                  <span className="col-span-2 font-mono text-[#24211e]">
                    {gmail?.connected ? gmail.email : "尚未連結"}
                  </span>
                </div>
              </div>
            )}

            {tab === "help" && (
              <div className="rounded-xl bg-white border border-[#e6e0d6] p-4 space-y-2.5 text-xs text-[#47413c] leading-relaxed">
                <div className="text-sm font-medium text-[#24211e]">使用說明</div>
                <p>
                  • <strong>Main 主聊天室</strong>：固定於左上角，負責接收近期信件與知識庫的主動提醒，也可直接接續對話。
                </p>
                <p>
                  • <strong>Sessions</strong>：每個主題獨立對話，彼此不干擾上下文。
                </p>
                <p>
                  • <strong>Mail</strong>：頂部 Banner 可隨時檢視本地 AI 郵件伺服器的往來信件。
                </p>
                <p>
                  • <strong>快捷鍵</strong>：按 <code className="px-1 py-0.5 rounded bg-[#f3efe9] font-mono">Ctrl + ,</code> 可快速開啟設定視窗。
                </p>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
