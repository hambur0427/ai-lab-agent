"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { LogOut, Mail, MessageSquare, Shield, Sparkles } from "lucide-react";
import { useAuth } from "@/context/AuthContext";

export function Navbar() {
  const { user, logout } = useAuth();
  const pathname = usePathname();

  if (!user) return null;

  const isChat = pathname === "/" || pathname === "";
  const isMail = pathname?.startsWith("/mail");
  const isAdmin = pathname?.startsWith("/admin");

  return (
    <header className="h-13 shrink-0 border-b border-[#e6e0d6] bg-[#faf8f5]/90 backdrop-blur-md px-5 flex items-center justify-between">
      <div className="flex items-center gap-6">
        <Link
          href="/"
          className="flex items-center gap-2 text-sm font-semibold tracking-tight text-[#24211e] hover:text-[#c86442] transition"
        >
          <span className="w-6 h-6 rounded-lg bg-[#f7e8e1] border border-[#ebc9b8] flex items-center justify-center">
            <Sparkles className="w-3.5 h-3.5 text-[#c86442]" />
          </span>
          <span>實驗室小助手</span>
        </Link>

        <nav className="flex items-center gap-1">
          <Link
            href="/"
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition ${
              isChat
                ? "bg-[#efeae2] text-[#24211e]"
                : "text-[#766f67] hover:text-[#24211e] hover:bg-[#f3efe9]"
            }`}
          >
            <MessageSquare className="w-3.5 h-3.5" />
            <span>對話</span>
          </Link>

          <Link
            href="/mail/"
            className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition ${
              isMail
                ? "bg-[#efeae2] text-[#24211e]"
                : "text-[#766f67] hover:text-[#24211e] hover:bg-[#f3efe9]"
            }`}
          >
            <Mail className="w-3.5 h-3.5" />
            <span>Mail</span>
          </Link>

          {user.role === "admin" && (
            <Link
              href="/admin/"
              className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-medium transition ${
                isAdmin
                  ? "bg-[#efeae2] text-[#24211e]"
                  : "text-[#766f67] hover:text-[#24211e] hover:bg-[#f3efe9]"
              }`}
            >
              <Shield className="w-3.5 h-3.5" />
              <span>管理後台</span>
            </Link>
          )}
        {user.role === "admin" && <Link className="px-3 py-2 text-sm font-semibold text-[#396558]" href="/admin/agents/">Agents</Link>}</nav>
      </div>

      <div className="flex items-center gap-3">
        <div className="flex items-center gap-2 text-xs text-[#766f67]">
          <span className="font-mono text-[#3d3833]">{user.username}</span>
          <span className="px-2 py-0.5 rounded-full text-[11px] bg-[#f3efe9] text-[#6b635b] border border-[#e6e0d6]">
            {user.role}
          </span>
        </div>
        <button
          onClick={logout}
          className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs text-[#766f67] hover:text-[#24211e] hover:bg-[#efeae2] transition cursor-pointer"
        >
          <LogOut className="w-3.5 h-3.5" />
          <span>登出</span>
        </button>
      </div>
    </header>
  );
}

