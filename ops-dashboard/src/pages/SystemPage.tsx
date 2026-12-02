import { useQuery } from "@tanstack/react-query";
import { get, type System } from "../api/client";
import { Badge, Empty, Failed, Loading } from "../components/ui";
import ui from "../components/ui.module.css";
import { useEggs } from "../eggs/EggsContext";
import { CAPTURE_ALIVE } from "../eggs/eggs";
import { ago } from "../format";

const HEARTBEAT_FRESH_S = 90;

type CapturePlugin = { plugin: string; mode?: string; heartbeat_at?: string; last_event_at?: string; last_error?: string | null };

export function SystemPage() {
  const { enabled } = useEggs();
  const q = useQuery({ queryKey: ["system"], queryFn: () => get<System>("/system") });
  if (q.isPending) return <Loading />;
  if (q.error) return <Failed error={q.error} />;
  const s = q.data;
  const capture = (s.capture ?? null) as CapturePlugin[] | null;
  const allFresh = capture !== null && capture.length > 0 && capture.every(
    (p) => p.heartbeat_at && q.dataUpdatedAt - new Date(p.heartbeat_at).getTime() < HEARTBEAT_FRESH_S * 1000);

  return (
    <>
      <h1>System</h1>
      <h2>Capture plugins</h2>
      {capture === null ? (
        <Empty plain="Capture service not reporting yet (arrives with the capture split)." />
      ) : (
        <>
          {enabled && allFresh && <p className={ui.muted}>{CAPTURE_ALIVE}</p>}
          <table>
            <thead><tr><th>Plugin</th><th>Mode</th><th>Heartbeat</th><th>Last event</th><th>Last error</th></tr></thead>
            <tbody>
              {capture.map((p) => (
                <tr key={p.plugin}>
                  <td>{p.plugin}</td><td>{p.mode ?? "-"}</td><td>{ago(p.heartbeat_at)}</td>
                  <td>{ago(p.last_event_at)}</td><td>{p.last_error ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      <h2>Job queue</h2>
      {s.jobs.length === 0 ? <Empty plain="No jobs." /> : (
        <table>
          <thead><tr><th>Kind</th><th>Status</th><th>Count</th></tr></thead>
          <tbody>
            {s.jobs.map((j) => (
              <tr key={`${j.kind}-${j.status}`}><td>{j.kind}</td><td><Badge value={j.status} /></td><td>{j.n}</td></tr>
            ))}
          </tbody>
        </table>
      )}
      <p className={ui.muted}>
        Oldest due job waiting: {s.oldest_due_job_age_s === null || s.oldest_due_job_age_s === undefined
          ? "none" : `${Math.round(s.oldest_due_job_age_s)} s`}
      </p>

      <h2>Kafka consumer lag</h2>
      {s.consumer_lag ? <pre>{JSON.stringify(s.consumer_lag, null, 2)}</pre> : (
        <Empty plain="No event bus yet (arrives with the capture split)." />
      )}

      <h2>AI investigator</h2>
      <p>Mode <code>{s.llm_mode}</code> · runs today {s.llm_runs_today} of {s.llm_max_runs_per_day}</p>

      <h2>Profiles</h2>
      <p>Last profile sync {ago(s.last_profile_sync)}</p>
    </>
  );
}
