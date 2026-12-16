"use client";

import { FormEvent, KeyboardEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowUp,
  Bell,
  ChevronRight,
  HelpCircle,
  LogOut,
  MessageSquare,
  Plug,
  Plus,
  RefreshCw,
  Settings,
  Sliders,
  Sparkles,
  Square,
  Trash2,
  User,
} from "lucide-react";
import { useAuth } from "@/context/AuthContext";
import { Navbar } from "@/components/Navbar";
import { MarkdownRenderer } from "@/components/MarkdownRenderer";
import { SettingsModal, SettingsTab } from "@/components/SettingsModal";
import { apiFetch } from "@/lib/api";

interface ChatMsg {
  id: string;
  role: "user" | "assistant";
  content: string;
  sourceAgent?: string | null;
  createdAt?: string;
}

interface ChatSession {
  id: string;
  title: string;
  updatedAt: number;
  messages: ChatMsg[];
}

const MAIN_ROOM_ID = "__MAIN__";

const SUGGESTIONS = [
  "幫我檢查最近 Gmail 有什麼重要待辦？",
  "把 Gmail 巡檢改成每 15 分鐘一次",
  "如何申請 GPU Server 與 Open WebUI 帳號？",
];

function createEmptySession(): ChatSession {
  return {
    id: `s-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
    title: "新對話",
    updatedAt: Date.now(),
    messages: [],
  };
}

export default function ChatPage() {
  const { user, loading, logout } = useAuth();
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeId, setActiveId] = useState<string>(MAIN_ROOM_ID);
  const [mainMessages, setMainMessages] = useState<ChatMsg[]>([]);
  const [mainUnread, setMainUnread] = useState<number>(0);
  const [checkingMain, setCheckingMain] = useState(false);

  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<SettingsTab>("connectors");
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const abortControllerRef = useRef<AbortController | null>(null);
  const menuContainerRef = useRef<HTMLDivElement | null>(null);

  const storageKey = user ? `lab_rag_sessions_${user.username}` : "";
  const isMainActive = activeId === MAIN_ROOM_ID;

  // Load saved local sessions
  useEffect(() => {
    if (!storageKey) return;
    try {
      const raw = window.localStorage.getItem(storageKey);
      if (raw) {
        const parsed: ChatSession[] = JSON.parse(raw);
        if (Array.isArray(parsed)) {
          setSessions(parsed);
          return;
        }
      }
    } catch {
      // Ignore corrupted localStorage
    }
    setSessions([]);
  }, [storageKey]);

  useEffect(() => {
    if (!storageKey) return;
    try {
      window.localStorage.setItem(storageKey, JSON.stringify(sessions));
    } catch {
      // Ignore quota errors
    }
  }, [storageKey, sessions]);

  // Fetch & poll Main chatroom feed from backend SQLite
  const fetchMainFeed = useCallback(
    async (markReadIfActive = false) => {
      if (!user) return;
      try {
        const res = await apiFetch("/v1/main/messages");
        if (res.status === 401) {
          logout();
          return;
        }
        if (!res.ok) return;
        const data = await res.json();
        const mapped: ChatMsg[] = (data.messages || []).map(
          (m: {
            msg_id: string;
            role: string;
            content: string;
            source_agent?: string | null;
            created_at?: string;
          }) => ({
            id: m.msg_id,
            role: m.role === "user" ? "user" : "assistant",
            content: m.content,
            sourceAgent: m.source_agent || null,
            createdAt: m.created_at,
          })
        );
        if (!sending) {
          setMainMessages(mapped);
        }
        const unread = Number(data.unread_count || 0);
        if (markReadIfActive && isMainActive && unread > 0) {
          setMainUnread(0);
          apiFetch("/v1/main/read", { method: "POST" }).catch(() => {});
        } else {
          setMainUnread(isMainActive ? 0 : unread);
        }
      } catch {
        // Ignore transient network errors
      }
    },
    [user, logout, sending, isMainActive]
  );

  useEffect(() => {
    if (!user) return;
    fetchMainFeed(true);
    const timer = window.setInterval(() => fetchMainFeed(true), 20000);
    return () => window.clearInterval(timer);
  }, [user, fetchMainFeed]);

  const activeSession = sessions.find((s) => s.id === activeId);
  const messages = isMainActive ? mainMessages : activeSession?.messages || [];

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [input]);

  // Close bottom-left popover on outside click & support Ctrl+, shortcut
  useEffect(() => {
    const onDocClick = (e: MouseEvent) => {
      if (menuContainerRef.current && !menuContainerRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key === ",") {
        e.preventDefault();
        setMenuOpen(false);
        setSettingsTab("connectors");
        setSettingsOpen(true);
      } else if (e.key === "Escape") {
        setMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, []);

  const openSettingsTab = (tab: SettingsTab) => {
    setMenuOpen(false);
    setSettingsTab(tab);
    setSettingsOpen(true);
  };

  const handleSelectMain = () => {
    if (sending) return;
    setActiveId(MAIN_ROOM_ID);
    setMainUnread(0);
    apiFetch("/v1/main/read", { method: "POST" }).catch(() => {});
    fetchMainFeed(true);
  };

  const handleManualMainCheck = async () => {
    if (checkingMain) return;
    setCheckingMain(true);
    try {
      await apiFetch("/v1/main/check-now", { method: "POST" });
      await fetchMainFeed(true);
    } finally {
      setCheckingMain(false);
    }
  };

  const handleNewSession = () => {
    if (sending) return;
    const next = createEmptySession();
    setSessions((prev) => [next, ...prev]);
    setActiveId(next.id);
    setInput("");
  };

  const handleDeleteSession = (id: string) => {
    if (sending) return;
    setSessions((prev) => {
      const remaining = prev.filter((s) => s.id !== id);
      if (id === activeId) {
        setActiveId(MAIN_ROOM_ID);
      }
      return remaining;
    });
  };

  const handleStopGenerating = () => {
    abortControllerRef.current?.abort();
  };

  const sendMessage = async (overrideQuery?: string) => {
    const query = (overrideQuery ?? input).trim();
    if (!query || sending) return;

    const targetIsMain = isMainActive;
    const sessionId = activeSession?.id;
    if (!targetIsMain && !sessionId) return;

    const controller = new AbortController();
    abortControllerRef.current = controller;
    setInput("");
    setSending(true);

    const userMsg: ChatMsg = {
      id: `u-${Date.now()}`,
      role: "user",
      content: query,
    };
    const assistantId = `a-${Date.now() + 1}`;
    const assistantPlaceholder: ChatMsg = {
      id: assistantId,
      role: "assistant",
      content: "",
    };

    const historyForApi = messages
      .filter((m) => m.content.trim().length > 0)
      .slice(-16)
      .map((m) => ({
        role: m.role,
        content: m.content.split("\n\n---\n### 引用來源")[0].trim(),
      }));

    if (targetIsMain) {
      setMainMessages((prev) => [...prev, userMsg, assistantPlaceholder]);
    } else if (sessionId) {
      setSessions((prev) =>
        prev.map((s) => {
          if (s.id !== sessionId) return s;
          const nextTitle =
            s.messages.length === 0
              ? query.slice(0, 20) + (query.length > 20 ? "..." : "")
              : s.title;
          return {
            ...s,
            title: nextTitle,
            updatedAt: Date.now(),
            messages: [...s.messages, userMsg, assistantPlaceholder],
          };
        })
      );
    }

    const updateAssistant = (content: string) => {
      if (targetIsMain) {
        setMainMessages((prev) =>
          prev.map((m) => (m.id === assistantId ? { ...m, content } : m))
        );
      } else if (sessionId) {
        setSessions((prev) =>
          prev.map((s) =>
            s.id === sessionId
              ? {
                  ...s,
                  updatedAt: Date.now(),
                  messages: s.messages.map((m) =>
                    m.id === assistantId ? { ...m, content } : m
                  ),
                }
              : s
          )
        );
      }
    };

    let fullText = "";
    try {
      const res = await apiFetch("/v1/chat/completions", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        signal: controller.signal,
        body: JSON.stringify({
          model: "lab-rag",
          stream: true,
          session_type: targetIsMain ? "main" : "session",
          messages: [...historyForApi, { role: "user", content: query }],
        }),
      });
      if (res.status === 401) {
        logout();
        return;
      }
      if (!res.ok || !res.body) {
        const errData = await res.json().catch(() => ({}));
        throw new Error(errData.detail || `HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";

      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const events = buffer.split("\n\n");
        buffer = events.pop() || "";

        for (const eventBlock of events) {
          for (const line of eventBlock.split("\n")) {
            const trimmed = line.trim();
            if (!trimmed.startsWith("data:")) continue;
            const payload = trimmed.slice(5).trim();
            if (payload === "[DONE]") continue;
            try {
              const parsed = JSON.parse(payload);
              const delta = parsed.choices?.[0]?.delta?.content;
              if (delta) {
                fullText += delta;
                updateAssistant(fullText);
              }
            } catch {
              // Ignore incomplete JSON fragments
            }
          }
        }
      }
      updateAssistant(fullText || "（無回覆內容）");
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        updateAssistant(fullText ? `${fullText}\n\n*（已停止生成）*` : "*（已停止生成）*");
      } else {
        const msg = err instanceof Error ? err.message : String(err);
        updateAssistant(`發生錯誤：${msg}`);
      }
    } finally {
      abortControllerRef.current = null;
      setSending(false);
    }
  };

  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    sendMessage();
  };

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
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
        {/* Warm Ivory Duet Sidebar */}
        <aside className="w-60 shrink-0 border-r border-[#e6e0d6] bg-[#f3efe9] p-3 flex flex-col gap-2.5">
          {/* Pinned Main Chatroom */}
          <div
            onClick={handleSelectMain}
            className={`group flex items-center justify-between gap-2 px-3 py-2.5 rounded-xl text-[13px] cursor-pointer border transition ${
              isMainActive
                ? "bg-white border-[#dfd7cb] text-[#24211e] font-medium shadow-2xs"
                : "bg-[#faf8f5]/70 border-[#e6e0d6] text-[#5e5750] hover:bg-white"
            }`}
          >
            <div className="flex items-center gap-2 min-w-0">
              <Sparkles className="w-3.5 h-3.5 shrink-0 text-[#c86442]" />
              <span className="truncate">Main</span>
            </div>
            <div className="flex items-center gap-1.5">
              {mainUnread > 0 && (
                <span className="min-w-4 h-4 px-1 rounded-full bg-[#c86442] text-white text-[10px] font-bold flex items-center justify-center">
                  {mainUnread}
                </span>
              )}
              <button
                onClick={(e) => {
                  e.stopPropagation();
                  handleManualMainCheck();
                }}
                disabled={checkingMain}
                title="立即巡檢提醒"
                className="opacity-65 hover:opacity-100 text-[#6b635b] hover:text-[#c86442] p-0.5 transition cursor-pointer"
              >
                <RefreshCw className={`w-3 h-3 ${checkingMain ? "animate-spin" : ""}`} />
              </button>
            </div>
          </div>

          <div className="border-t border-[#e6e0d6] pt-2.5 flex items-center justify-between px-1">
            <span className="text-[11px] font-medium text-[#8a8279]">對話 Sessions</span>
            <button
              onClick={handleNewSession}
              disabled={sending}
              title="新增獨立對話"
              className="flex items-center gap-1 px-2 py-1 rounded-lg bg-white hover:bg-[#faf8f5] border border-[#e2dbd0] text-[11px] text-[#3d3833] disabled:opacity-40 transition cursor-pointer"
            >
              <Plus className="w-3 h-3" />
              <span>新對話</span>
            </button>
          </div>

          {/* Individual Session List */}
          <div className="flex-1 overflow-y-auto space-y-0.5 pr-0.5">
            {sessions.length === 0 ? (
              <div className="px-3 py-4 text-[11px] text-[#999087] text-center">
                點右上角「新對話」建立獨立主題
              </div>
            ) : (
              sessions.map((s) => {
                const isActive = s.id === activeId;
                return (
                  <div
                    key={s.id}
                    onClick={() => !sending && setActiveId(s.id)}
                    className={`group flex items-center justify-between gap-2 px-3 py-2 rounded-xl text-[13px] cursor-pointer transition ${
                      isActive
                        ? "bg-white text-[#24211e] font-medium shadow-2xs border border-[#e6e0d6]"
                        : "text-[#6b635b] hover:bg-white/60 hover:text-[#24211e]"
                    }`}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <MessageSquare className="w-3.5 h-3.5 shrink-0 opacity-50" />
                      <span className="truncate">{s.title}</span>
                    </div>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        handleDeleteSession(s.id);
                      }}
                      title="刪除對話"
                      className="opacity-0 group-hover:opacity-100 text-[#999087] hover:text-red-600 p-0.5 transition cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                );
              })
            )}
          </div>

          {/* Bottom-left Popover Menu Trigger (Duet-style) */}
          <div ref={menuContainerRef} className="relative pt-2 border-t border-[#e6e0d6]">
            {menuOpen && (
              <div className="absolute bottom-full left-0 mb-2 w-56 rounded-2xl bg-white border border-[#e6e0d6] shadow-xl py-1.5 z-40">
                <button
                  onClick={() => openSettingsTab("connectors")}
                  className="w-full flex items-center justify-between px-3.5 py-2.5 text-[13px] text-[#2d2926] hover:bg-[#f6f2ec] transition cursor-pointer"
                >
                  <span className="flex items-center gap-2.5">
                    <Plug className="w-4 h-4 text-[#6b635b]" />
                    <span>Connectors</span>
                  </span>
                </button>
                <button
                  onClick={() => openSettingsTab("rules")}
                  className="w-full flex items-center justify-between px-3.5 py-2.5 text-[13px] text-[#2d2926] hover:bg-[#f6f2ec] transition cursor-pointer"
                >
                  <span className="flex items-center gap-2.5">
                    <Bell className="w-4 h-4 text-[#6b635b]" />
                    <span>提醒與事件規則</span>
                  </span>
                </button>
                <button
                  onClick={() => openSettingsTab("personalization")}
                  className="w-full flex items-center justify-between px-3.5 py-2.5 text-[13px] text-[#2d2926] hover:bg-[#f6f2ec] transition cursor-pointer"
                >
                  <span className="flex items-center gap-2.5">
                    <Sliders className="w-4 h-4 text-[#6b635b]" />
                    <span>個人化</span>
                  </span>
                </button>
                <button
                  onClick={() => openSettingsTab("profile")}
                  className="w-full flex items-center justify-between px-3.5 py-2.5 text-[13px] text-[#2d2926] hover:bg-[#f6f2ec] transition cursor-pointer"
                >
                  <span className="flex items-center gap-2.5">
                    <User className="w-4 h-4 text-[#6b635b]" />
                    <span>個人檔案</span>
                  </span>
                </button>
                <button
                  onClick={() => openSettingsTab("connectors")}
                  className="w-full flex items-center justify-between px-3.5 py-2.5 text-[13px] text-[#2d2926] hover:bg-[#f6f2ec] transition cursor-pointer"
                >
                  <span className="flex items-center gap-2.5">
                    <Settings className="w-4 h-4 text-[#6b635b]" />
                    <span>設定</span>
                  </span>
                  <span className="text-[11px] text-[#999087] font-mono">Ctrl+,</span>
                </button>

                <div className="my-1.5 border-t border-[#eee9e1]" />

                <button
                  onClick={() => openSettingsTab("help")}
                  className="w-full flex items-center justify-between px-3.5 py-2.5 text-[13px] text-[#2d2926] hover:bg-[#f6f2ec] transition cursor-pointer"
                >
                  <span className="flex items-center gap-2.5">
                    <HelpCircle className="w-4 h-4 text-[#6b635b]" />
                    <span>說明</span>
                  </span>
                  <ChevronRight className="w-3.5 h-3.5 text-[#999087]" />
                </button>
                <button
                  onClick={() => {
                    setMenuOpen(false);
                    logout();
                  }}
                  className="w-full flex items-center justify-between px-3.5 py-2.5 text-[13px] text-[#2d2926] hover:bg-[#f6f2ec] transition cursor-pointer"
                >
                  <span className="flex items-center gap-2.5">
                    <LogOut className="w-4 h-4 text-[#6b635b]" />
                    <span>登出</span>
                  </span>
                </button>
              </div>
            )}

            <button
              onClick={() => setMenuOpen((v) => !v)}
              className={`flex items-center justify-between w-full px-3 py-2 rounded-xl text-xs transition cursor-pointer ${
                menuOpen
                  ? "bg-white text-[#24211e] border border-[#e6e0d6] shadow-2xs"
                  : "text-[#5e5750] hover:text-[#24211e] hover:bg-white/70"
              }`}
            >
              <span className="flex items-center gap-2 min-w-0">
                <Settings className="w-3.5 h-3.5 shrink-0" />
                <span className="truncate font-medium">{user.username}</span>
              </span>
              <span className="text-[11px] text-[#999087]">設定</span>
            </button>
          </div>
        </aside>

        {/* Warm Ivory Chat Window */}
        <main className="flex-1 flex flex-col min-w-0 min-h-0">
          <div className="flex-1 overflow-y-auto px-5 md:px-10 py-8">
            <div className="max-w-2xl mx-auto space-y-6">
              {messages.length === 0 ? (
                <div className="pt-20 text-center space-y-6">
                  <div className="space-y-2">
                    <div className="w-10 h-10 rounded-2xl bg-[#f7e8e1] border border-[#ebc9b8] flex items-center justify-center mx-auto mb-3">
                      <Sparkles className="w-4 h-4 text-[#c86442]" />
                    </div>
                    <h2 className="text-2xl font-semibold tracking-tight text-[#24211e]">
                      {isMainActive ? "Main 主助理" : "有什麼我可以幫忙的？"}
                    </h2>
                    <p className="text-sm text-[#766f67]">
                      {isMainActive
                        ? "這裡會自動接收近期信件與知識庫的主動提醒，您也可以直接在此對話或調整提醒規則。"
                        : "我是實驗室小助手，任何實驗室相關問題都可以直接向我提問。"}
                    </p>
                  </div>

                  <div className="flex flex-wrap justify-center gap-2 pt-2">
                    {SUGGESTIONS.map((q) => (
                      <button
                        key={q}
                        onClick={() => sendMessage(q)}
                        className="px-3.5 py-2 rounded-xl bg-white hover:bg-[#f7e8e1]/60 border border-[#e6e0d6] hover:border-[#dfb5a0] text-xs text-[#47413c] hover:text-[#24211e] transition cursor-pointer shadow-2xs"
                      >
                        {q}
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                messages.map((msg) =>
                  msg.role === "user" ? (
                    <div key={msg.id} className="flex justify-end">
                      <div className="max-w-[82%] rounded-2xl rounded-tr-sm bg-[#efeae2] border border-[#e2dbd0] text-[#24211e] px-4 py-3 text-[14.5px] leading-relaxed whitespace-pre-wrap break-words shadow-2xs">
                        {msg.content}
                      </div>
                    </div>
                  ) : (
                    <div key={msg.id} className="flex items-start gap-3">
                      <div className="w-7 h-7 rounded-full bg-[#f7e8e1] border border-[#ebc9b8] flex items-center justify-center shrink-0 mt-1">
                        {msg.sourceAgent && !msg.sourceAgent.startsWith("main@") ? (
                          <Bell className="w-3.5 h-3.5 text-[#c86442]" />
                        ) : (
                          <Sparkles className="w-3.5 h-3.5 text-[#c86442]" />
                        )}
                      </div>
                      <div className="flex-1 min-w-0 max-w-[88%] rounded-2xl rounded-tl-sm bg-white border border-[#e6e0d6] px-5 py-3.5 shadow-2xs">
                        {msg.sourceAgent && !msg.sourceAgent.startsWith("main@") && (
                          <div className="text-[11px] font-mono text-[#999087] mb-1.5">
                            來自 {msg.sourceAgent}
                          </div>
                        )}
                        {msg.content ? (
                          <MarkdownRenderer content={msg.content} />
                        ) : (
                          <div className="inline-flex items-center gap-2 text-[#8a8279] text-xs py-1">
                            <span>思考中</span>
                            <span className="inline-flex gap-1">
                              <span className="typing-dot w-1.5 h-1.5 rounded-full bg-[#c86442]" />
                              <span className="typing-dot w-1.5 h-1.5 rounded-full bg-[#c86442]" />
                              <span className="typing-dot w-1.5 h-1.5 rounded-full bg-[#c86442]" />
                            </span>
                          </div>
                        )}
                      </div>
                    </div>
                  )
                )
              )}
              <div ref={bottomRef} />
            </div>
          </div>

          {/* Floating Warm Input Pill */}
          <div className="px-5 md:px-10 pb-5 pt-2">
            <form
              onSubmit={handleSubmit}
              className="max-w-2xl mx-auto flex items-end gap-2 rounded-2xl bg-white border border-[#dfd8cd] focus-within:border-[#c86442] px-4 py-2.5 shadow-sm transition"
            >
              <textarea
                ref={textareaRef}
                rows={1}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={isMainActive ? "在 Main 主聊天室對話或設定提醒..." : "向實驗室小助手提問..."}
                className="flex-1 resize-none bg-transparent py-1 text-[14.5px] text-[#24211e] placeholder-[#a69e94] focus:outline-none max-h-40 leading-relaxed"
              />
              {sending ? (
                <button
                  type="button"
                  onClick={handleStopGenerating}
                  title="停止生成"
                  className="w-8 h-8 shrink-0 rounded-full bg-[#c86442] hover:bg-[#b25435] text-white flex items-center justify-center transition cursor-pointer"
                >
                  <Square className="w-3.5 h-3.5 fill-current" />
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={!input.trim()}
                  title="送出"
                  className="w-8 h-8 shrink-0 rounded-full bg-[#c86442] hover:bg-[#b25435] disabled:bg-[#e6e0d6] disabled:text-[#a69e94] text-white flex items-center justify-center transition cursor-pointer"
                >
                  <ArrowUp className="w-4 h-4" />
                </button>
              )}
            </form>
          </div>
        </main>
      </div>

      <SettingsModal
        open={settingsOpen}
        initialTab={settingsTab}
        onClose={() => setSettingsOpen(false)}
        onMainUpdated={() => fetchMainFeed(true)}
      />
    </div>
  );
}
