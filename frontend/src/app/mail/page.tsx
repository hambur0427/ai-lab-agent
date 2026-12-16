"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import {
  ArrowLeft,
  Inbox,
  Mail,
  MailOpen,
  Pencil,
  RefreshCw,
  Reply,
  Search,
  Send,
  Star,
  X,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { Navbar } from "@/components/Navbar";
import { MarkdownRenderer } from "@/components/MarkdownRenderer";
import { apiFetch } from "@/lib/api";

interface AgentMail {
  mail_id: string;
  from_agent: string;
  to_agent: string;
  target_user: string | null;
  subject: string;
  body: string;
  priority: string;
  transport: string;
  status: "read" | "unread";
  starred: boolean;
  created_at: string;
}

type Folder = "inbox" | "starred" | "sent" | "all";

function formatMailTime(iso: string): string {
  if (!iso) return "";
  try {
    const d = new Date(iso);
    const now = new Date();
    const sameDay =
      d.getFullYear() === now.getFullYear() &&
      d.getMonth() === now.getMonth() &&
      d.getDate() === now.getDate();
    if (sameDay) {
      return d.toLocaleTimeString("zh-TW", { hour: "2-digit", minute: "2-digit", hour12: false });
    }
    return `${d.getMonth() + 1}月${d.getDate()}日`;
  } catch {
    return iso.slice(5, 16).replace("T", " ");
  }
}

function stripPreview(body: string): string {
  return body
    .replace(/[#*`>_~-]/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export default function MailPage() {
  const { user, loading, logout } = useAuth();
  const [mails, setMails] = useState<AgentMail[]>([]);
  const [folder, setFolder] = useState<Folder>("inbox");
  const [searchQuery, setSearchQuery] = useState("");
  const [openedId, setOpenedId] = useState<string | null>(null);

  const [myEmail, setMyEmail] = useState("");
  const [smtpRunning, setSmtpRunning] = useState(false);
  const [smtpAddress, setSmtpAddress] = useState("");
  const [busy, setBusy] = useState(false);

  // Gmail-style floating Compose window
  const [composeOpen, setComposeOpen] = useState(false);
  const [composeTo, setComposeTo] = useState("");
  const [composeSubject, setComposeSubject] = useState("");
  const [composeBody, setComposeBody] = useState("");
  const [sendingMail, setSendingMail] = useState(false);

  const loadMails = useCallback(async () => {
    setBusy(true);
    try {
      const res = await apiFetch("/v1/my-agent-mails?limit=150");
      if (res.status === 401) {
        logout();
        return;
      }
      if (!res.ok) return;
      const data = await res.json();
      setMails(data.mails || []);
      setSmtpRunning(Boolean(data.smtp_running));
      setSmtpAddress(data.smtp_address || "");
      setMyEmail(data.my_email || user?.agent_email || "");
    } finally {
      setBusy(false);
    }
  }, [logout, user?.agent_email]);

  useEffect(() => {
    if (user) {
      loadMails();
    }
  }, [user, loadMails]);

  const effectiveEmail = (myEmail || user?.agent_email || "").toLowerCase();

  const inboxMails = useMemo(
    () =>
      mails.filter(
        (m) =>
          m.from_agent.toLowerCase() !== effectiveEmail ||
          m.to_agent.toLowerCase() === effectiveEmail
      ),
    [mails, effectiveEmail]
  );

  const unreadInboxCount = useMemo(
    () => inboxMails.filter((m) => m.status === "unread").length,
    [inboxMails]
  );

  const filteredMails = useMemo(() => {
    let base: AgentMail[];
    if (folder === "inbox") {
      base = inboxMails;
    } else if (folder === "starred") {
      base = mails.filter((m) => m.starred);
    } else if (folder === "sent") {
      base = mails.filter((m) => m.from_agent.toLowerCase() === effectiveEmail);
    } else {
      base = mails;
    }

    const q = searchQuery.trim().toLowerCase();
    if (!q) return base;
    return base.filter(
      (m) =>
        m.subject.toLowerCase().includes(q) ||
        m.from_agent.toLowerCase().includes(q) ||
        m.to_agent.toLowerCase().includes(q) ||
        m.body.toLowerCase().includes(q)
    );
  }, [folder, inboxMails, mails, effectiveEmail, searchQuery]);

  const openedMail = useMemo(
    () => mails.find((m) => m.mail_id === openedId) || null,
    [mails, openedId]
  );

  const updateMailState = async (
    mailId: string,
    patch: { status?: "read" | "unread"; starred?: boolean }
  ) => {
    setMails((prev) =>
      prev.map((m) =>
        m.mail_id === mailId
          ? {
              ...m,
              status: patch.status ?? m.status,
              starred: patch.starred ?? m.starred,
            }
          : m
      )
    );
    await apiFetch(`/v1/my-agent-mails/${encodeURIComponent(mailId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
  };

  const handleOpenMail = (m: AgentMail) => {
    setOpenedId(m.mail_id);
    if (m.status === "unread") {
      updateMailState(m.mail_id, { status: "read" });
    }
  };

  const handleReply = (m: AgentMail) => {
    setComposeTo(m.from_agent);
    setComposeSubject(m.subject.startsWith("Re:") ? m.subject : `Re: ${m.subject}`);
    setComposeBody("");
    setComposeOpen(true);
  };

  const handleSendCompose = async (e: FormEvent) => {
    e.preventDefault();
    if (!composeTo.trim() || sendingMail) return;
    setSendingMail(true);
    try {
      const res = await apiFetch("/v1/my-agent-mails/send", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          to_agent: composeTo.trim(),
          subject: composeSubject.trim() || "(無主旨)",
          body: composeBody,
        }),
      });
      if (res.ok) {
        setComposeOpen(false);
        setComposeTo("");
        setComposeSubject("");
        setComposeBody("");
        await loadMails();
      }
    } finally {
      setSendingMail(false);
    }
  };

  const handleSendTest = async () => {
    setBusy(true);
    try {
      await apiFetch("/v1/my-agent-mails/test", { method: "POST" });
      await loadMails();
    } finally {
      setBusy(false);
    }
  };

  if (loading || !user) {
    return (
      <div className="min-h-screen flex items-center justify-center text-[#8a8279] text-xs">
        載入中...
      </div>
    );
  }

  return (
    <div className="h-screen flex flex-col bg-[#faf8f5]">
      <Navbar />

      <div className="flex-1 flex min-h-0">
        {/* Gmail-style Left Folder Sidebar */}
        <aside className="w-56 shrink-0 bg-[#f3efe9] border-r border-[#e6e0d6] p-3 flex flex-col gap-3">
          <button
            onClick={() => {
              setComposeTo(effectiveEmail);
              setComposeSubject("");
              setComposeBody("");
              setComposeOpen(true);
            }}
            className="flex items-center justify-center gap-2 w-full rounded-2xl bg-[#c86442] hover:bg-[#b25435] text-white py-2.5 text-xs font-medium shadow-xs transition cursor-pointer"
          >
            <Pencil className="w-3.5 h-3.5" />
            <span>撰寫</span>
          </button>

          <nav className="space-y-0.5 flex-1">
            {[
              { id: "inbox" as Folder, label: "收件匣", icon: Inbox, count: unreadInboxCount },
              {
                id: "starred" as Folder,
                label: "已加星號",
                icon: Star,
                count: mails.filter((m) => m.starred).length,
              },
              { id: "sent" as Folder, label: "寄件備份", icon: Send, count: 0 },
              { id: "all" as Folder, label: "所有郵件", icon: Mail, count: mails.length },
            ].map(({ id, label, icon: Icon, count }) => {
              const active = folder === id;
              return (
                <button
                  key={id}
                  onClick={() => {
                    setFolder(id);
                    setOpenedId(null);
                  }}
                  className={`w-full flex items-center justify-between px-3 py-2 rounded-xl text-xs transition cursor-pointer ${
                    active
                      ? "bg-[#f7e8e1] text-[#9f4528] font-semibold"
                      : "text-[#5e5750] hover:bg-white/60 hover:text-[#24211e]"
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon className="w-4 h-4" />
                    <span>{label}</span>
                  </span>
                  {count > 0 && (
                    <span className="text-[11px] tabular-nums opacity-80">{count}</span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Bottom SMTP & Address Info */}
          <div className="pt-3 border-t border-[#e6e0d6] space-y-1.5 px-1">
            <div className="text-[11px] font-mono text-[#47413c] truncate" title={effectiveEmail}>
              {effectiveEmail}
            </div>
            <div className="flex items-center gap-1.5 text-[11px] text-[#8a8279]">
              <span
                className={`w-2 h-2 rounded-full ${
                  smtpRunning ? "bg-emerald-500" : "bg-amber-400"
                }`}
              />
              <span className="truncate">
                {smtpRunning ? `SMTP ${smtpAddress}` : "直寫模式"}
              </span>
            </div>
          </div>
        </aside>

        {/* Main Gmail Content Pane */}
        <main className="flex-1 flex flex-col min-w-0 min-h-0">
          {/* Gmail-style Search & Action Header */}
          <div className="px-5 py-2.5 border-b border-[#e6e0d6] bg-[#faf8f5] flex items-center justify-between gap-3 shrink-0">
            <div className="relative flex-1 max-w-xl">
              <Search className="w-4 h-4 text-[#8a8279] absolute left-3.5 top-1/2 -translate-y-1/2" />
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="搜尋郵件（寄件者、主旨或內文）..."
                className="w-full rounded-full bg-[#efeae2]/80 focus:bg-white border border-transparent focus:border-[#dfd8cd] pl-10 pr-4 py-1.5 text-xs text-[#24211e] placeholder-[#8a8279] focus:outline-none transition"
              />
            </div>

            <div className="flex items-center gap-2">
              <button
                onClick={handleSendTest}
                disabled={busy}
                className="px-3 py-1.5 rounded-lg text-xs bg-white hover:bg-[#f3efe9] text-[#47413c] border border-[#e2dbd0] disabled:opacity-40 transition cursor-pointer"
              >
                測試信
              </button>
              <button
                onClick={loadMails}
                disabled={busy}
                title="重新整理"
                className="p-2 rounded-lg text-[#6b635b] hover:text-[#24211e] hover:bg-[#efeae2] disabled:opacity-40 transition cursor-pointer"
              >
                <RefreshCw className={`w-4 h-4 ${busy ? "animate-spin" : ""}`} />
              </button>
            </div>
          </div>

          {/* Either Detail View or Gmail Single-Row List View */}
          {openedMail ? (
            <div className="flex-1 overflow-y-auto bg-white">
              {/* Detail Toolbar */}
              <div className="sticky top-0 z-10 bg-white/95 backdrop-blur-xs border-b border-[#eee9e1] px-6 py-2.5 flex items-center gap-2">
                <button
                  onClick={() => setOpenedId(null)}
                  className="p-1.5 rounded-lg text-[#5e5750] hover:bg-[#f3efe9] transition cursor-pointer"
                  title="返回列表"
                >
                  <ArrowLeft className="w-4 h-4" />
                </button>
                <button
                  onClick={() =>
                    updateMailState(openedMail.mail_id, { starred: !openedMail.starred })
                  }
                  className="p-1.5 rounded-lg text-[#5e5750] hover:bg-[#f3efe9] transition cursor-pointer"
                  title="星號"
                >
                  <Star
                    className={`w-4 h-4 ${
                      openedMail.starred ? "fill-amber-400 text-amber-500" : ""
                    }`}
                  />
                </button>
                <button
                  onClick={() => {
                    updateMailState(openedMail.mail_id, { status: "unread" });
                    setOpenedId(null);
                  }}
                  className="p-1.5 rounded-lg text-[#5e5750] hover:bg-[#f3efe9] transition cursor-pointer"
                  title="標示為未讀"
                >
                  <Mail className="w-4 h-4" />
                </button>
              </div>

              {/* Detail Body */}
              <div className="max-w-3xl mx-auto px-6 py-6 space-y-5">
                <div className="flex items-center gap-2.5 flex-wrap">
                  <h1 className="text-xl font-normal text-[#24211e]">{openedMail.subject}</h1>
                  <span className="px-2 py-0.5 rounded text-[11px] bg-[#f3efe9] text-[#6b635b]">
                    {openedMail.transport}
                  </span>
                </div>

                <div className="flex items-start justify-between gap-4 pb-4 border-b border-[#f0ebe3]">
                  <div className="flex items-center gap-3">
                    <div className="w-9 h-9 rounded-full bg-[#f7e8e1] border border-[#ebc9b8] text-[#b25435] font-semibold text-sm flex items-center justify-center uppercase shrink-0">
                      {openedMail.from_agent.slice(0, 1)}
                    </div>
                    <div>
                      <div className="text-sm font-semibold text-[#24211e]">
                        {openedMail.from_agent.split("@")[0]}{" "}
                        <span className="font-normal text-xs font-mono text-[#8a8279]">
                          &lt;{openedMail.from_agent}&gt;
                        </span>
                      </div>
                      <div className="text-xs text-[#766f67]">
                        寄給 <span className="font-mono">{openedMail.to_agent}</span>
                      </div>
                    </div>
                  </div>
                  <div className="text-xs text-[#8a8279] shrink-0">
                    {openedMail.created_at.slice(0, 19).replace("T", " ")} UTC
                  </div>
                </div>

                <div className="pl-12">
                  <MarkdownRenderer content={openedMail.body} />

                  <div className="pt-6">
                    <button
                      onClick={() => handleReply(openedMail)}
                      className="inline-flex items-center gap-1.5 px-4 py-2 rounded-full text-xs font-medium border border-[#d6cfc4] text-[#47413c] hover:bg-[#f3efe9] transition cursor-pointer"
                    >
                      <Reply className="w-3.5 h-3.5" />
                      <span>回覆</span>
                    </button>
                  </div>
                </div>
              </div>
            </div>
          ) : (
            <div className="flex-1 overflow-y-auto">
              {filteredMails.length === 0 ? (
                <div className="py-24 text-center text-xs text-[#8a8279] space-y-2">
                  <MailOpen className="w-8 h-8 mx-auto text-[#c9c0b5]" />
                  <p>此分類目前沒有郵件</p>
                </div>
              ) : (
                <div className="divide-y divide-[#ece6dd]">
                  {filteredMails.map((m) => {
                    const isUnread = m.status === "unread";
                    const senderName = m.from_agent.split("@")[0];
                    const preview = stripPreview(m.body);
                    return (
                      <div
                        key={m.mail_id}
                        onClick={() => handleOpenMail(m)}
                        className={`group flex items-center gap-3 px-4 py-2.5 text-[13px] cursor-pointer transition hover:shadow-xs ${
                          isUnread
                            ? "bg-white text-[#1f1c19]"
                            : "bg-[#f6f3ed]/80 text-[#5e5750] hover:bg-[#faf8f5]"
                        }`}
                      >
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            updateMailState(m.mail_id, { starred: !m.starred });
                          }}
                          title="星號"
                          className="p-0.5 text-[#a69e94] hover:text-amber-500 cursor-pointer shrink-0"
                        >
                          <Star
                            className={`w-4 h-4 ${
                              m.starred ? "fill-amber-400 text-amber-500" : ""
                            }`}
                          />
                        </button>

                        <div
                          className={`w-36 sm:w-44 truncate shrink-0 ${
                            isUnread ? "font-semibold text-[#1f1c19]" : "font-normal"
                          }`}
                        >
                          {folder === "sent" ? `寄給：${m.to_agent.split("@")[0]}` : senderName}
                        </div>

                        <div className="flex-1 min-w-0 truncate">
                          <span className={isUnread ? "font-semibold text-[#1f1c19]" : ""}>
                            {m.subject}
                          </span>
                          {preview && (
                            <span className="text-[#8a8279] font-normal"> — {preview}</span>
                          )}
                        </div>

                        <div
                          className={`text-xs shrink-0 tabular-nums ${
                            isUnread ? "font-semibold text-[#24211e]" : "text-[#8a8279]"
                          }`}
                        >
                          {formatMailTime(m.created_at)}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}
        </main>
      </div>

      {/* Gmail-style Bottom-Right Floating Compose Window */}
      {composeOpen && (
        <div className="fixed bottom-0 right-6 z-50 w-full max-w-md rounded-t-2xl bg-white border border-b-0 border-[#dcd5ca] shadow-2xl overflow-hidden flex flex-col">
          <div className="px-4 py-2.5 bg-[#f3efe9] border-b border-[#e6e0d6] flex items-center justify-between">
            <span className="text-xs font-semibold text-[#24211e]">新郵件（本地 SMTP）</span>
            <button
              onClick={() => setComposeOpen(false)}
              className="text-[#766f67] hover:text-[#24211e] p-0.5 rounded cursor-pointer"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
          <form onSubmit={handleSendCompose} className="flex flex-col">
            <input
              type="text"
              required
              value={composeTo}
              onChange={(e) => setComposeTo(e.target.value)}
              placeholder="收件者（例如：admin@agent.prlab.io）"
              className="px-4 py-2 text-xs text-[#24211e] border-b border-[#f0ebe3] focus:outline-none"
            />
            <input
              type="text"
              required
              value={composeSubject}
              onChange={(e) => setComposeSubject(e.target.value)}
              placeholder="主旨"
              className="px-4 py-2 text-xs text-[#24211e] border-b border-[#f0ebe3] focus:outline-none"
            />
            <textarea
              rows={8}
              required
              value={composeBody}
              onChange={(e) => setComposeBody(e.target.value)}
              placeholder="輸入信件內容..."
              className="px-4 py-3 text-xs text-[#24211e] resize-none focus:outline-none leading-relaxed"
            />
            <div className="px-4 py-2.5 border-t border-[#f0ebe3] flex items-center justify-between">
              <span className="text-[11px] font-mono text-[#8a8279] truncate">
                From: {effectiveEmail}
              </span>
              <button
                type="submit"
                disabled={sendingMail}
                className="flex items-center gap-1.5 px-4 py-1.5 rounded-full text-xs font-medium bg-[#c86442] hover:bg-[#b25435] text-white disabled:opacity-40 transition cursor-pointer"
              >
                <Send className="w-3.5 h-3.5" />
                <span>{sendingMail ? "傳送中..." : "傳送"}</span>
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}
