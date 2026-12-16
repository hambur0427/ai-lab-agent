"use client";

import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { apiFetch, AuthUser, clearToken, getToken, setToken } from "@/lib/api";

interface AuthContextValue {
  user: AuthUser | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthContextValue | undefined>(undefined);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();
  const pathname = usePathname();

  const logout = useCallback(() => {
    void apiFetch("/v1/mail/forget", {method: "POST", keepalive: true}).catch(() => {});
    clearToken();
    setUser(null);
    router.replace("/login/");
  }, [router]);

  const checkSession = useCallback(async () => {
    const token = getToken();
    if (!token) {
      setUser(null);
      setLoading(false);
      return;
    }
    try {
      const res = await apiFetch("/auth/me");
      if (!res.ok) {
        clearToken();
        setUser(null);
      } else {
        const data: AuthUser = await res.json();
        setUser(data);
      }
    } catch {
      clearToken();
      setUser(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    checkSession();
  }, [checkSession]);

  useEffect(() => {
    if (loading) return;
    const isLoginPage = pathname?.startsWith("/login");
    const isAdminPage = pathname?.startsWith("/admin");

    if (!user && !isLoginPage) {
      router.replace("/login/");
    } else if (user && isLoginPage) {
      router.replace("/");
    } else if (user && isAdminPage && user.role !== "admin") {
      router.replace("/");
    }
  }, [user, loading, pathname, router]);

  const login = useCallback(
    async (username: string, password: string) => {
      const res = await apiFetch("/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username, password }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || "帳號或密碼錯誤");
      }
      setToken(data.access_token);
      setUser({
        username: data.username,
        role: data.role,
        agent_email: data.agent_email,
      });
      router.replace("/");
    },
    [router]
  );

  return (
    <AuthContext.Provider value={{ user, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within AuthProvider");
  }
  return ctx;
}
