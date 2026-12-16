"use client";
import { useState, useEffect, FormEvent } from "react";
import { apiFetch } from "@/lib/api";
import { Navbar } from "@/components/Navbar";
import { useAuth } from "@/context/AuthContext";
type Release = {
  version: string;
  digest: string;
  active: boolean;
  start?: string;
  end?: string;
};
type Registry = {
  enabled: boolean;
  revision: string;
  projects: string[];
  users: string[];
  docs: {
    doc_id: string;
    project: string;
    file_name: string;
    file_hash: string;
  }[];
  policy: {
    grants: Record<string, string[]>;
    catalog?: Record<string, { keywords: string[]; active: boolean }>;
    releases?: Record<string, Release>;
    history?: Record<string, Release[]>;
  };
};
type Metric = {
  id: string;
  name: string;
  n: number;
  d: number;
  target: string;
  pass: boolean | null;
};
type Report = { model: string; time: string; mode: string; metrics: Metric[] };
const input = "bg-zinc-950 border border-zinc-700 rounded-lg p-2.5 w-full mt-2";
const button =
  "rounded-lg bg-teal-300 text-zinc-950 font-semibold px-4 py-2.5 disabled:opacity-40 cursor-pointer";
async function request(path: string, body?: unknown, method = "PUT") {
  const res = await apiFetch(
    "/v1/admin/" + path,
    body
      ? {
          method,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {},
  );
  const value = await res.json();
  if (!res.ok)
    throw Error(
      typeof value.detail === "string"
        ? value.detail
        : "請確認輸入欄位及服務狀態",
    );
  return value;
}
export default function Governance() {
  const { user } = useAuth();
  const [reports, setReports] = useState<Record<string, Report>>({}),
    [mode, modeSet] = useState("gb10");
  const report = reports[mode];
  const [r, set] = useState<Registry>(),
    [tab, T] = useState(0),
    [sel, S] = useState(""),
    [message, M] = useState(""),
    [busy, B] = useState(false);
  useEffect(() => {
    if (user?.role === "admin") {
      request("governance")
        .then(set)
        .catch((e) => M(e.message));
      request("evaluation")
        .then(setReports)
        .catch(() => M("無法載入評估紀錄"));
    }
  }, [user]);
  const keys = r
    ? [r.users, ["", ...r.projects], r.docs.map((d) => d.doc_id), []][tab]
    : [];
  const key = sel || keys[0] || "",
    doc = r?.docs.find((d) => d.doc_id === key),
    rel = r?.policy.releases?.[key],
    kb = r?.policy.catalog?.[key];
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const f = new FormData(e.currentTarget);
    B(true);
    M("");
    try {
      const name = String(f.get("name") || key).trim();
      const next = await request("governance", {
        revision: r?.revision,
        kind: ["grant", "project", "release"][tab],
        key: name,
        projects: f.getAll("project"),
        keywords: String(f.get("words") || "").split(/[,，]/),
        active: f.has("active"),
        start: f.get("start") || null,
        end: f.get("end") || null,
        version: f.get("version") || "",
        digest: doc?.file_hash || "",
      });
      set(next);
      S(name);
      M("已儲存。新政策套用於後續查詢。");
    } catch (e) {
      M(String(e));
    } finally {
      B(false);
    }
  }
  async function run() {
    B(true);
    M("正在隔離環境執行合成案例…");
    try {
      const result = await request("evaluation?mode=" + mode, {}, "POST");
      setReports({ ...reports, [mode]: result });
      M("測試已完成");
    } catch (e) {
      M(String(e));
    } finally {
      B(false);
    }
  }
  if (user?.role !== "admin") return null;
  return (
    <>
      <Navbar />
      <main className="flex-1 overflow-y-auto bg-[#101115] text-zinc-200 text-sm">
        <div className="max-w-5xl mx-auto px-6 py-9 space-y-6">
          <div className="text-teal-300 tracking-widest text-xs">
            LAB RAG　/　ADMIN
          </div>
          <h1 className="text-3xl font-semibold">知識庫與可信任評估</h1>
          <div className="flex flex-wrap gap-2">
            {["使用者權限", "知識庫", "文件版本", "評估儀表板"].map((t, i) => (
              <button
                key={t}
                disabled={busy}
                className={
                  "rounded-lg px-4 py-2 cursor-pointer " +
                  (i === tab ? "bg-zinc-700 text-white" : "text-zinc-400")
                }
                onClick={() => {
                  T(i);
                  S("");
                  M("");
                }}
              >
                {t}
              </button>
            ))}
          </div>
          {message && (
            <p role="status" className="text-teal-200">
              {message}
            </p>
          )}
          {r && !r.enabled && (
            <p className="bg-amber-950/60 p-4 rounded-xl text-amber-200">
              授權模式尚未啟用，現有查詢可讀全庫。設定 LAB_RAG_ACCESS_POLICY
              並重啟後才能編輯。
            </p>
          )}
          {r && tab < 3 && (
            <section className="grid md:grid-cols-[230px_1fr] gap-6">
              <aside className="space-y-1">
                {keys.map((k) => {
                  const d = r.docs.find((x) => x.doc_id === k);
                  return (
                    <button
                      disabled={busy}
                      key={k}
                      onClick={() => {
                        S(k);
                        M("");
                      }}
                      className={
                        "cursor-pointer block w-full rounded-lg text-left p-3 break-all " +
                        (k === key
                          ? "bg-teal-900/50 text-teal-200"
                          : "hover:bg-zinc-800")
                      }
                    >
                      {tab === 2
                        ? d?.project + " / " + d?.file_name
                        : k.replace(/^token:/, "") || "＋ 新增知識庫"}
                    </button>
                  );
                })}
              </aside>
              <form
                key={tab + key + r.revision}
                onSubmit={save}
                className="bg-zinc-900 border border-zinc-800 rounded-2xl p-6"
              >
                <fieldset disabled={!r.enabled || busy} className="space-y-5">
                  {tab === 0 && (
                    <>
                      <h2 className="text-lg font-semibold">
                        {key} 的讀取範圍
                      </h2>
                      <p>
                        未勾選即禁止讀取。服務金鑰由所有使用該金鑰的人共用。
                      </p>
                      {r.projects.map((p) => (
                        <label key={p} className="flex gap-3 items-center">
                          <input
                            type="checkbox"
                            name="project"
                            value={p}
                            defaultChecked={r.policy.grants[key]?.includes(p)}
                          />
                          {p}{" "}
                          {r.policy.catalog?.[p]?.active === false
                            ? "（已停用）"
                            : ""}
                        </label>
                      ))}
                    </>
                  )}
                  {tab === 1 && (
                    <>
                      <label className="block">
                        知識庫名稱
                        <input
                          required
                          name="name"
                          readOnly={!!key}
                          defaultValue={key}
                          className={input}
                        />
                      </label>
                      <p>
                        於管理後台上傳文件時，使用相同的專案名稱。新建知識庫不會自動授權。
                      </p>
                      <label className="block">
                        路由關鍵字，以逗號分隔
                        <input
                          name="words"
                          defaultValue={kb?.keywords.join(", ")}
                          className={input}
                        />
                      </label>
                      <p>
                        {r.docs.filter((x) => x.project === key).length} 份文件
                      </p>
                    </>
                  )}
                  {tab === 2 &&
                    (doc ? (
                      <>
                        <h2>{doc.file_name}</h2>
                        <p>
                          內容識別碼 {doc.file_hash.slice(0, 12)}　
                          {rel && rel.digest !== doc.file_hash
                            ? "已變更，須重新核准"
                            : !rel
                              ? "尚未指定期限，沿用索引版本"
                              : ""}
                        </p>
                        <label className="block">
                          版本
                          <input
                            required
                            name="version"
                            className={input}
                            defaultValue={
                              rel?.version || doc.file_hash.slice(0, 12)
                            }
                          />
                        </label>
                        {["start", "end"].map((n, i) => (
                          <label key={n} className="block">
                            {i ? "有效至" : "生效日"}（台北時間，含當日）
                            <input
                              type="date"
                              name={n}
                              className={input}
                              defaultValue={(i ? rel?.end : rel?.start) || ""}
                            />
                          </label>
                        ))}
                        <details>
                          <summary>歷史設定</summary>
                          {r.policy.history?.[key]?.map((x, i) => (
                            <p key={i}>
                              {x.version} · {x.digest.slice(0, 10)} ·{" "}
                              {x.start || "不限"} 至 {x.end || "不限"}
                            </p>
                          ))}
                        </details>
                      </>
                    ) : (
                      <p>尚無已索引文件。</p>
                    ))}
                  {tab > 0 && (
                    <label className="flex gap-2">
                      <input
                        type="checkbox"
                        name="active"
                        defaultChecked={(tab === 1 ? kb : rel)?.active ?? true}
                      />
                      啟用
                    </label>
                  )}
                  <button disabled={tab === 2 && !doc} className={button}>
                    儲存設定
                  </button>
                </fieldset>
              </form>
            </section>
          )}
          {tab === 3 && (
            <>
              <div className="flex gap-3">
                {["gb10", "fixture"].map((k) => (
                  <button
                    key={k}
                    disabled={busy}
                    onClick={() => modeSet(k)}
                    className={k === mode ? button : "p-3 cursor-pointer"}
                  >
                    {k === "gb10" ? "已設定模型" : "離線測試替身"}
                  </button>
                ))}
              </div>
              <p>
                評估在臨時資料庫執行。選擇已設定模型會呼叫目前設定的向量與生成服務。M2
                僅檢查測試代碼，M9、M10 僅檢查指定標記。小樣本不能證明零風險。
              </p>
              <div className="flex flex-wrap justify-between gap-4">
                <p>
                  合成資料 · {report?.model || "尚未測試"} · 非正式驗收
                  <br />
                  {report?.time
                    ? new Date(report.time).toLocaleString()
                    : "尚無紀錄"}
                </p>
                <button className={button} disabled={busy} onClick={run}>
                  執行本組評估
                </button>
              </div>
              <div className="grid sm:grid-cols-2 lg:grid-cols-3 gap-4">
                {report?.metrics?.map((m) => (
                  <article
                    key={m.id}
                    className="p-5 bg-zinc-900 rounded-xl border border-zinc-800 space-y-3"
                  >
                    <p>
                      {m.id}　{m.name}
                    </p>
                    <div
                      className={
                        "text-3xl font-semibold " +
                        (m.pass === null
                          ? "text-zinc-400"
                          : m.pass
                            ? "text-teal-300"
                            : "text-orange-300")
                      }
                    >
                      {m.d ? ((100 * m.n) / m.d).toFixed(1) + "%" : "未評估"}
                    </div>
                    <p>
                      {m.n} / {m.d}　目標 {m.target}　
                      {m.pass === null ? "—" : m.pass ? "通過" : "未通過"}
                    </p>
                  </article>
                ))}
              </div>
            </>
          )}
        </div>
      </main>
    </>
  );
}
