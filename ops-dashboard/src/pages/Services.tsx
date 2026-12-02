import { Link, useParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { ApiError, get, type ServiceDetail, type ServiceSummary } from "../api/client";
import { Badge, Empty, Failed, Loading } from "../components/ui";
import ui from "../components/ui.module.css";
import { ago, shortTime } from "../format";
import { NotFound } from "./NotFound";

export function Services() {
  const q = useQuery({ queryKey: ["services"], queryFn: () => get<ServiceSummary[]>("/services") });
  return (
    <>
      <h1>Services</h1>
      {q.isPending ? <Loading /> : q.error ? <Failed error={q.error} /> : q.data.length === 0 ? (
        <Empty plain="No service profiles synced yet." />
      ) : (
        <table>
          <thead><tr><th>Service</th><th>Owner</th><th>Profile</th><th>Source</th><th>Synced</th></tr></thead>
          <tbody>
            {q.data.map((s) => (
              <tr key={s.name}>
                <td><Link to={`/services/${encodeURIComponent(s.name)}`}>{s.name}</Link></td>
                <td>{s.owner ?? "-"}</td>
                <td><Badge value={s.valid ? "valid" : "invalid"} /></td>
                <td><code>{s.source}:{s.path}@{s.ref.slice(0, 8)}</code></td>
                <td>{ago(s.loaded_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function ServicePage() {
  const { name = "" } = useParams();
  const q = useQuery({
    queryKey: ["service", name],
    queryFn: () => get<ServiceDetail>(`/services/${encodeURIComponent(name)}`),
  });
  if (q.isPending) return <Loading />;
  if (q.error) return q.error instanceof ApiError && q.error.status === 404 ? <NotFound /> : <Failed error={q.error} />;
  const s = q.data;
  return (
    <>
      <h1>{s.name} <Badge value={s.valid ? "valid" : "invalid"} /></h1>
      <div className={ui.panel}>
        <div className={ui.row}>
          <span>owner {s.owner ?? "-"}</span>
          <span>source <code>{s.source}:{s.path}</code></span>
          <span>ref <code>{s.ref}</code></span>
          <span>synced {shortTime(s.loaded_at)}</span>
        </div>
        {s.errors.length > 0 && (
          <ul className={ui.fail}>{s.errors.map((e) => <li key={e}>{e}</li>)}</ul>
        )}
        {s.resolve_error && <p className={ui.fail}>{s.resolve_error}</p>}
      </div>

      <h2>Recent runs</h2>
      {s.runs.length === 0 ? <Empty plain="No runs for this service yet." /> : (
        <table>
          <thead><tr><th>Run</th><th>Playbook</th><th>Status</th><th>Started</th><th>Finished</th></tr></thead>
          <tbody>
            {s.runs.map((r) => (
              <tr key={r.id}>
                <td><Link to={`/runs/${r.id}`}>{r.id}</Link></td><td>{r.playbook}</td>
                <td><Badge value={r.status} /></td><td>{shortTime(r.started_at)}</td><td>{shortTime(r.finished_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Profile (as written)</h2>
      <pre>{JSON.stringify(s.profile, null, 2)}</pre>
      <h2>Resolved (archetype + profile + lab overrides)</h2>
      {s.resolved ? <pre>{JSON.stringify(s.resolved, null, 2)}</pre> : <Empty plain="Not resolved: the profile is invalid." />}

      <h2>Profile history</h2>
      <table>
        <thead><tr><th>Ref</th><th>Valid</th><th>Seen</th><th>Latest</th><th>Errors</th></tr></thead>
        <tbody>
          {s.history.map((h) => (
            <tr key={h.id}>
              <td><code>{h.ref.slice(0, 12)}</code></td><td><Badge value={h.valid ? "valid" : "invalid"} /></td>
              <td>{shortTime(h.loaded_at)}</td><td>{h.is_latest ? "yes" : ""}</td><td>{h.errors.join("; ")}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
