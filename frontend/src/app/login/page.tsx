"use client";

import { FormEvent, useState } from "react";
import { ArrowRight, Sparkles } from "lucide-react";
import { useAuth } from "@/context/AuthContext";

export default function LoginPage() {
  const { login, loading } = useAuth();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      await login(username.trim(), password);
    } catch (err) {
      setError(err instanceof Error ? err.message : "登入失敗");
    } finally {
      setSubmitting(false);
    }
  };

  if (loading) {
    return (
      <div className="min-h-screen flex items-center justify-center text-[#8a8279] text-xs">
        載入中...
      </div>
    );
  }

  return (
    <div className="min-h-screen flex items-center justify-center p-6 bg-[#faf8f5]">
      <div className="w-full max-w-sm">
        <div className="mb-8 text-center">
          <div className="w-11 h-11 rounded-2xl bg-[#f7e8e1] border border-[#ebc9b8] flex items-center justify-center mx-auto mb-4">
            <Sparkles className="w-5 h-5 text-[#c86442]" />
          </div>
          <h1 className="text-xl font-semibold tracking-tight text-[#24211e]">實驗室小助手</h1>
          <p className="text-xs text-[#766f67] mt-1.5">登入以存取實驗室知識庫</p>
        </div>

        <div className="bg-white border border-[#e6e0d6] rounded-2xl p-6 shadow-sm">
          {error && (
            <div className="mb-4 px-3 py-2 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="space-y-4">
            <div>
              <label className="block text-xs text-[#6b635b] mb-1.5">帳號</label>
              <input
                type="text"
                required
                autoComplete="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="輸入帳號"
                className="w-full rounded-xl bg-[#faf8f5] border border-[#dfd8cd] px-3.5 py-2.5 text-sm text-[#24211e] placeholder-[#a69e94] focus:outline-none focus:border-[#c86442] transition"
              />
            </div>
            <div>
              <label className="block text-xs text-[#6b635b] mb-1.5">密碼</label>
              <input
                type="password"
                required
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="輸入密碼"
                className="w-full rounded-xl bg-[#faf8f5] border border-[#dfd8cd] px-3.5 py-2.5 text-sm text-[#24211e] placeholder-[#a69e94] focus:outline-none focus:border-[#c86442] transition"
              />
            </div>
            <button
              type="submit"
              disabled={submitting}
              className="w-full mt-2 flex items-center justify-center gap-1.5 rounded-xl bg-[#c86442] hover:bg-[#b25435] disabled:opacity-50 py-2.5 text-sm font-medium text-white transition cursor-pointer"
            >
              <span>{submitting ? "登入中..." : "登入"}</span>
              {!submitting && <ArrowRight className="w-4 h-4" />}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
