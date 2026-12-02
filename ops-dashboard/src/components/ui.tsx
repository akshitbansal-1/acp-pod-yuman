import { useEffect, useState, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import rehypeSanitize from "rehype-sanitize";
import { useEggs } from "../eggs/EggsContext";
import { loadingLine } from "../eggs/eggs";
import s from "./ui.module.css";

export function Badge({ value }: { value: string | null | undefined }) {
  if (!value) return <span className={s.muted}>-</span>;
  return <span className={`${s.badge} ${s[value] ?? ""}`}>{value}</span>;
}

export function Loading() {
  const { enabled } = useEggs();
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setTick((n) => n + 1), 1500);
    return () => clearInterval(t);
  }, []);
  return <p className={s.empty}>{enabled ? `${loadingLine(tick)}...` : "Loading..."}</p>;
}

export function Empty({ plain, egg }: { plain: string; egg?: string }) {
  const { enabled } = useEggs();
  return <p className={s.empty}>{enabled && egg ? egg : plain}</p>;
}

export function Failed({ error }: { error: unknown }) {
  return <p className={s.fail}>Could not load: {error instanceof Error ? error.message : String(error)}</p>;
}

export function Markdown({ text }: { text: string }) {
  return (
    <div className={s.note}>
      <ReactMarkdown rehypePlugins={[rehypeSanitize]}>{text}</ReactMarkdown>
    </div>
  );
}

export function Panel({ children }: { children: ReactNode }) {
  return <div className={s.panel}>{children}</div>;
}

/** Track label; in captain mode the pilot gets a small cap. */
export function Track({ track }: { track: string | null | undefined }) {
  const { captain } = useEggs();
  if (!track) return <span className={s.muted}>-</span>;
  return (
    <span>
      {track}
      {captain && track === "pilot" && (
        <svg aria-label="pilot cap" width="16" height="10" viewBox="0 0 16 10" style={{ marginLeft: 4 }}>
          <path d="M1 8 Q8 0 15 8 Z" fill="currentColor" />
          <rect x="0" y="8" width="16" height="2" rx="1" fill="currentColor" />
        </svg>
      )}
    </span>
  );
}
