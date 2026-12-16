import type { Metadata } from "next";
import { AuthProvider } from "@/context/AuthContext";
import "./globals.css";

export const metadata: Metadata = {
  title: "實驗室小助手",
  description: "全地端實驗室知識庫 RAG 查詢與管理系統",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="zh-Hant">
      <body className="bg-[#faf8f5] text-[#24211e] antialiased min-h-screen selection:bg-[#c86442]/20">
        <AuthProvider>{children}</AuthProvider>
      </body>
    </html>
  );
}
