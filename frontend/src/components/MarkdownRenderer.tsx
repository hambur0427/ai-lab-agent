"use client";

import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

interface MarkdownRendererProps {
  content: string;
}

function normalizeMarkdownForRender(raw: string): string {
  let text = String(raw || "").replace(/\r\n/g, "\n");

  const trimmed = text.trim();
  if (/^```(?:markdown|md)\n[\s\S]*\n```$/i.test(trimmed)) {
    text = trimmed.replace(/^```(?:markdown|md)\n/i, "").replace(/\n```$/, "");
  }

  text = text.replace(
    /\*\*([^*\n]+?)\*\*/g,
    (match, inner: string) => {
      if (/^[「『（《【〈“‘(]/.test(inner) || /[」』）》】〉”’)：；，。！？)]$/.test(inner)) {
        return ` **${inner}** `;
      }
      return match;
    }
  );

  return text;
}

export function MarkdownRenderer({ content }: MarkdownRendererProps) {
  const normalized = normalizeMarkdownForRender(content);

  return (
    <div className="text-[14.5px] leading-7 text-[#2d2926] space-y-2.5 break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => (
            <h1 className="text-lg font-semibold text-[#1f1c19] tracking-tight mt-3 mb-1.5 pb-1 border-b border-[#e6e0d6]">
              {children}
            </h1>
          ),
          h2: ({ children }) => (
            <h2 className="text-base font-semibold text-[#1f1c19] tracking-tight mt-3.5 mb-1.5">
              {children}
            </h2>
          ),
          h3: ({ children }) => (
            <h3 className="text-[15px] font-semibold text-[#2d2926] mt-3 mb-1">
              {children}
            </h3>
          ),
          h4: ({ children }) => (
            <h4 className="text-sm font-semibold text-[#47413c] mt-2.5 mb-1">{children}</h4>
          ),
          p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
          strong: ({ children }) => (
            <strong className="font-semibold text-[#181512]">{children}</strong>
          ),
          em: ({ children }) => <em className="italic text-[#5e5750]">{children}</em>,
          del: ({ children }) => <del className="line-through text-[#999087]">{children}</del>,
          ul: ({ children }) => (
            <ul className="list-disc pl-5 space-y-1 my-2 marker:text-[#c86442]/80">{children}</ul>
          ),
          ol: ({ children }) => (
            <ol className="list-decimal pl-5 space-y-1 my-2 marker:text-[#c86442]/90">
              {children}
            </ol>
          ),
          li: ({ children }) => <li className="leading-7">{children}</li>,
          blockquote: ({ children }) => (
            <blockquote className="border-l-2 border-[#c86442] bg-[#faf4ef] px-3.5 py-2 my-2.5 rounded-r-lg text-[#4f4740]">
              {children}
            </blockquote>
          ),
          hr: () => <hr className="border-[#e6e0d6] my-3.5" />,
          a: ({ href, children }) => (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-[#b85535] underline decoration-[#c86442]/40 underline-offset-4 hover:text-[#964227] transition"
            >
              {children}
            </a>
          ),
          code: ({ className, children, ...props }) => {
            const textStr = String(children ?? "");
            const isBlock = Boolean(className) || textStr.includes("\n");
            if (isBlock) {
              return (
                <code className={`font-mono text-[13px] text-[#2d2926] ${className || ""}`} {...props}>
                  {children}
                </code>
              );
            }
            return (
              <code
                className="bg-[#f3ede4] text-[#9f4528] px-1.5 py-0.5 rounded-md font-mono text-[12.5px] border border-[#e7dfd4]"
                {...props}
              >
                {children}
              </code>
            );
          },
          pre: ({ children }) => (
            <pre className="bg-[#f4f0e8] border border-[#e6dfd4] rounded-xl p-3.5 overflow-x-auto my-2.5">
              {children}
            </pre>
          ),
          table: ({ children }) => (
            <div className="overflow-x-auto my-2.5 rounded-xl border border-[#e6e0d6]">
              <table className="w-full border-collapse text-xs bg-[#fdfcfa]">
                {children}
              </table>
            </div>
          ),
          thead: ({ children }) => <thead className="bg-[#f3efe9]">{children}</thead>,
          th: ({ children }) => (
            <th className="border-b border-[#e6e0d6] px-3 py-2 text-left font-semibold text-[#3d3833]">
              {children}
            </th>
          ),
          td: ({ children }) => (
            <td className="border-b border-[#eee9e1] px-3 py-2 text-[#47413c]">{children}</td>
          ),
        }}
      >
        {normalized}
      </ReactMarkdown>
    </div>
  );
}
