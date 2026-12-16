"use client";
import { Navbar } from "@/components/Navbar";
import { apiFetch } from "@/lib/api";
import { useEffect, useState, FormEvent } from "react";
type Agent = {
  name: string;
  description: string;
  capabilities: string[];
  email: string;
  status: string;
  last: number | null;
  external: boolean;
  has_token: boolean;
};
type Keys = { name: string; token: string; mail_key?: string };
const btn =
  "rounded-lg border border-[#ded9ce] bg-white px-3 py-2 text-sm cursor-pointer hover:bg-[#f5f4ef] disabled:opacity-50";
const primary =
  "rounded-lg bg-[#245c4e] px-4 py-2 text-white cursor-pointer disabled:opacity-50";
const input =
  "block mt-2 w-full rounded-lg border border-[#dad6ce] bg-white p-3";
const labels: Record<string, string> = {
  online: "在線",
  busy: "忙碌",
  offline: "離線",
  unhealthy: "心跳逾時",
  pending: "處理中",
  failed: "待重試",
  disabled: "已停用",
  conflict: "信箱已存在",
};
async function api(path = "", method = "GET", body?: unknown) {
  const r = await apiFetch("/v1/admin/agents" + path, {
    method,
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const x = await r.json();
  if (!r.ok)
    throw Error(
      typeof x.detail === "string" ? x.detail : "請確認名稱與能力格式",
    );
  return x;
}
export default function Agents() {
  const [rows, R] = useState<Agent[]>([]),
    [form, F] = useState<Agent | null | undefined>(),
    [keys, K] = useState<Keys>(),
    [err, E] = useState(""),
    [busy, B] = useState(false),
    [q, Q] = useState("");
  async function reload() {
    try {
      R(await api());
      E("");
    } catch (e) {
      E(String(e));
    }
  }
  useEffect(() => {
    reload();
    const t = setInterval(reload, 30000);
    return () => clearInterval(t);
  }, []);
  async function change(path: string, method = "POST", data?: unknown) {
    B(true);
    E("");
    try {
      const x = await api(path, method, data);
      if (x.token) K(x);
      F(undefined);
      await reload();
    } catch (e) {
      await reload();
      E(String(e));
    } finally {
      B(false);
    }
  }
  function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const d = new FormData(e.currentTarget);
    change(form ? "/" + form.name : "", form ? "PUT" : "POST", {
      name: d.get("name"),
      description: d.get("description"),
      capabilities: String(d.get("caps"))
        .trim()
        .split(/[,，\s]+/)
        .filter(Boolean),
    });
  }
  return (
    <>
      <Navbar />
      <main className="mx-auto max-w-6xl px-6 py-10 text-[#282722] text-sm space-y-6">
        <header className="flex justify-between gap-4 items-center">
          <div>
            <p className="text-xs font-semibold tracking-widest text-[#447061]">
              LAB.INTERNAL　/　AGENT REGISTRY
            </p>
            <h1 className="font-semibold text-3xl mt-2">Agent 管理</h1>
            <p className="text-stone-500 mt-2">
              {rows.length} 個已登錄 ·{" "}
              {rows.filter((a) => ["online", "busy"].includes(a.status)).length}{" "}
              個在線 · 每 30 秒更新
            </p>
          </div>
          <button
            className={primary}
            disabled={busy || !!keys}
            onClick={() => F(null)}
          >
            ＋ 建立 Agent
          </button>
        </header>
        {err && (
          <p role="alert" className="bg-red-50 text-red-800 p-4 rounded-xl">
            {err}
          </p>
        )}
        {keys && (
          <section className="bg-amber-50 border border-amber-200 p-5 rounded-xl space-y-3">
            <b>{keys.name} 的新憑證只顯示一次，請存入安全的密碼管理器。</b>
            {[
              ["Registry Token", keys.token],
              ["Stalwart API Key", keys.mail_key],
            ].map(
              ([title, key]) =>
                key && (
                  <label className="block" key={title}>
                    {title}
                    <input
                      className={input}
                      readOnly
                      type="password"
                      value={key}
                      onFocus={(e) => e.target.select()}
                    />
                    <button
                      className={btn}
                      onClick={() => navigator.clipboard.writeText(key)}
                    >
                      複製 {title}
                    </button>
                  </label>
                ),
            )}
            <button className={primary} onClick={() => K(undefined)}>
              已保存，清除畫面
            </button>
          </section>
        )}
        {form !== undefined && (
          <form
            key={form?.name || "new"}
            onSubmit={save}
            className="bg-white p-6 border border-stone-200 rounded-xl space-y-4"
          >
            <h2 className="font-semibold text-lg">
              {form ? "編輯資料" : "建立身分與 Stalwart 信箱"}
            </h2>
            <label className="block">
              名稱（小寫英文開頭，以 -agent 結尾）
              <input
                className={input}
                name="name"
                required
                readOnly={!!form}
                defaultValue={form?.name}
                placeholder="gpu-agent"
                pattern="[a-z][a-z0-9\-]{1,39}-agent"
              />
            </label>
            <label className="block">
              職責
              <input
                name="description"
                className={input}
                required
                maxLength={240}
                defaultValue={form?.description}
              />
            </label>
            <label className="block">
              能力（使用逗號分隔，僅供探索，不會授權工具）
              <input
                className={input}
                name="caps"
                defaultValue={form?.capabilities.join(", ")}
                placeholder="gpu.status, gpu.report"
              />
            </label>
            <div className="flex gap-3">
              <button className={primary} disabled={busy}>
                {busy ? "處理中…" : form ? "儲存" : "建立並發放金鑰"}
              </button>
              <button
                type="button"
                className={btn}
                onClick={() => F(undefined)}
              >
                取消
              </button>
            </div>
          </form>
        )}
        <input
          className={input}
          placeholder="搜尋名稱、工作內容或能力"
          value={q}
          onChange={(e) => Q(e.target.value)}
        />
        {rows
          .filter((a) =>
            [a.name, a.description, ...a.capabilities]
              .join(" ")
              .toLowerCase()
              .includes(q.toLowerCase()),
          )
          .map((a) => (
            <article
              key={a.name}
              className="border rounded-xl bg-white border-stone-200 p-5 space-y-3"
            >
              <div className="flex justify-between gap-2">
                <h2 className="font-semibold text-lg">{a.name}</h2>
                <span className="bg-stone-100 rounded-full px-3 py-1">
                  {labels[a.status]}
                </span>
              </div>
              <p>{a.description}</p>
              <p className="text-stone-500">
                {a.email} · {a.external ? "既有信箱，外部管理" : "Stalwart"} ·
                最後心跳{" "}
                {a.last ? new Date(a.last * 1000).toLocaleString() : "尚未收到"}
              </p>
              <div className="flex gap-2 flex-wrap">
                {a.capabilities.map((c) => (
                  <code
                    key={c}
                    className="bg-emerald-50 px-2 py-1 rounded text-emerald-900"
                  >
                    {c}
                  </code>
                ))}
              </div>
              <fieldset
                disabled={busy || !!keys}
                className="flex flex-wrap gap-2"
              >
                <button className={btn} onClick={() => F(a)}>
                  編輯
                </button>
                {a.has_token || a.external ? (
                  <button
                    className={btn}
                    onClick={() => {
                      if (
                        !a.has_token ||
                        confirm("現有 Registry Token 將失效。繼續？")
                      )
                        change("/" + a.name + "/token");
                    }}
                  >
                    {a.has_token ? "重發" : "建立"} Registry Token
                  </button>
                ) : null}
                {!a.external && a.status !== "conflict" && (
                  <>
                    <button
                      className={btn}
                      onClick={() => {
                        if (confirm("將重新發放兩把金鑰，舊金鑰會失效。繼續？"))
                          change("/" + a.name + "/issue");
                      }}
                    >
                      {a.status === "disabled"
                        ? "重新啟用"
                        : a.has_token
                          ? "輪替兩把金鑰"
                          : "重試建立"}
                    </button>
                    {a.status !== "disabled" && (
                      <button
                        className={btn}
                        onClick={() => {
                          if (
                            confirm(
                              "撤銷平台發出的兩把金鑰，保留信箱和郵件。繼續？",
                            )
                          )
                            change("/" + a.name + "/disable");
                        }}
                      >
                        停用
                      </button>
                    )}
                  </>
                )}
              </fieldset>
            </article>
          ))}
      </main>
    </>
  );
}
