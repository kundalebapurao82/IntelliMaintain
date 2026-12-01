import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";

export function Markdown({ children }: { children: string }) {
  return (
    <div className="prose-chat text-sm leading-relaxed text-ink break-words">
      <ReactMarkdown remarkPlugins={[remarkGfm]}
        components={{ a: ({ node, ...props }) => <a {...props} className="text-accent underline" target="_blank" rel="noreferrer" /> }}>
        {children}
      </ReactMarkdown>
    </div>
  );
}
