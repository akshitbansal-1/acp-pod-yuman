import { Link, useParams, useSearchParams } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { ApiError, get, type Incident, type IncidentDetail } from "../api/client";
import { Badge, Empty, Failed, Loading, Markdown } from "../components/ui";
import ui from "../components/ui.module.css";
import { EMPTY_INCIDENTS } from "../eggs/eggs";
import { shortTime } from "../format";
import { NotFound } from "./NotFound";

export function Incidents() {
  const [params, setParams] = useSearchParams();
  const status = params.get("status") ?? "";
  const q = useQuery({
    queryKey: ["incidents", status],
    queryFn: () => get<Incident[]>("/incidents", { status }),
  });
  return (
    <>
      <h1>Incidents</h1>
      <p>
        <label>Status{" "}
          <select value={status} onChange={(e) => setParams(e.target.value ? { status: e.target.value } : {})}>
            <option value="">all</option>
            <option value="open">open</option>
            <option value="resolved">resolved</option>
          </select>
        </label>
      </p>
      {q.isPending ? <Loading /> : q.error ? <Failed error={q.error} /> : q.data.length === 0 ? (
        <Empty plain="No incidents." egg={status !== "resolved" ? EMPTY_INCIDENTS : undefined} />
      ) : (
        <table>
          <thead><tr><th>Incident</th><th>Name</th><th>Service</th><th>Severity</th><th>Status</th><th>Opened</th><th>Resolved</th></tr></thead>
          <tbody>
            {q.data.map((i) => (
              <tr key={i.id}>
                <td><Link to={`/incidents/${i.id}`}>{i.id}</Link></td>
                <td>{i.name}</td><td>{i.service ?? "-"}</td><td><Badge value={i.severity} /></td>
                <td><Badge value={i.status} /></td><td>{shortTime(i.opened_at)}</td><td>{shortTime(i.resolved_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

export function IncidentPage() {
  const { id = "" } = useParams();
  const q = useQuery({ queryKey: ["incident", id], queryFn: () => get<IncidentDetail>(`/incidents/${id}`) });
  if (q.isPending) return <Loading />;
  if (q.error) return q.error instanceof ApiError && q.error.status === 404 ? <NotFound /> : <Failed error={q.error} />;
  const i = q.data;
  return (
    <>
      <h1>{i.id} · {i.name} <Badge value={i.status} /></h1>
      <div className={ui.panel}>
        <div className={ui.row}>
          <span>service {i.service ?? "-"}</span>
          <span>severity <Badge value={i.severity} /></span>
          <span>source {i.source}</span>
          <span>opened {shortTime(i.opened_at)}</span>
          <span>resolved {shortTime(i.resolved_at)}</span>
        </div>
      </div>
      <h2>Notes</h2>
      {i.notes.length === 0 ? <Empty plain="No notes yet." /> : i.notes.map((n) => (
        <div key={n.id}>
          <span className={ui.muted}>
            {n.kind} · {shortTime(n.created_at)}
            {n.run_id && <> · run <Link to={`/runs/${n.run_id}`}>{n.run_id}</Link></>}
          </span>
          <Markdown text={n.markdown} />
        </div>
      ))}
    </>
  );
}
