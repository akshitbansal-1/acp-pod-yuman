import { Link } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { get, type Incident, type Run, type ServiceSummary } from "../api/client";
import { Badge, Empty, Failed, Loading, Track } from "../components/ui";
import { EMPTY_INCIDENTS, EMPTY_RUNS } from "../eggs/eggs";
import { ago, progress } from "../format";

export function Overview() {
  const services = useQuery({ queryKey: ["services"], queryFn: () => get<ServiceSummary[]>("/services") });
  const runs = useQuery({
    queryKey: ["runs", "deploy_verify"],
    queryFn: () => get<Run[]>("/runs", { playbook: "deploy_verify", limit: 20 }),
  });
  const open = useQuery({
    queryKey: ["incidents", "open"],
    queryFn: () => get<Incident[]>("/incidents", { status: "open" }),
  });
  const active = runs.data?.filter((r) => r.status === "pending" || r.status === "running") ?? [];
  const recent = runs.data?.filter((r) => !active.includes(r)).slice(0, 10) ?? [];

  return (
    <>
      <h1>Overview</h1>
      <h2>Services</h2>
      {services.isPending ? <Loading /> : services.error ? <Failed error={services.error} /> : services.data.length === 0 ? (
        <Empty plain="No service profiles synced yet." />
      ) : (
        <table>
          <thead>
            <tr><th>Service</th><th>Owner</th><th>Last deploy</th><th>Track</th><th>Last verdict</th><th>Open incidents</th></tr>
          </thead>
          <tbody>
            {services.data.map((s) => (
              <tr key={s.name}>
                <td><Link to={`/services/${encodeURIComponent(s.name)}`}>{s.name}</Link>{!s.valid && <> <Badge value="invalid" /></>}</td>
                <td>{s.owner ?? "-"}</td>
                <td>{s.last_version ?? "-"} <span title={s.last_deploy_at ?? ""}>{ago(s.last_deploy_at)}</span></td>
                <td><Track track={s.last_track} /></td>
                <td>{s.last_run_id ? <Link to={`/runs/${s.last_run_id}`}><Badge value={s.last_run_status} /></Link> : "-"}</td>
                <td>{s.open_incidents}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Verifications in progress</h2>
      {runs.isPending ? <Loading /> : runs.error ? <Failed error={runs.error} /> : active.length === 0 ? (
        <Empty plain="None running." />
      ) : (
        <RunTable runs={active} showProgress />
      )}

      <h2>Open incidents</h2>
      {open.isPending ? <Loading /> : open.error ? <Failed error={open.error} /> : open.data.length === 0 ? (
        <Empty plain="No open incidents." egg={EMPTY_INCIDENTS} />
      ) : (
        <table>
          <thead><tr><th>Incident</th><th>Name</th><th>Service</th><th>Severity</th><th>Opened</th></tr></thead>
          <tbody>
            {open.data.map((i) => (
              <tr key={i.id}>
                <td><Link to={`/incidents/${i.id}`}>{i.id}</Link></td>
                <td>{i.name}</td><td>{i.service ?? "-"}</td><td><Badge value={i.severity} /></td><td>{ago(i.opened_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h2>Recent verifications</h2>
      {runs.data && (recent.length === 0 && active.length === 0 ? (
        <Empty plain="No deploy verifications yet." egg={EMPTY_RUNS} />
      ) : (
        <RunTable runs={recent} />
      ))}
    </>
  );
}

function RunTable({ runs, showProgress = false }: { runs: Run[]; showProgress?: boolean }) {
  return (
    <table>
      <thead><tr><th>Run</th><th>Service</th><th>Version</th><th>Status</th><th>Started</th></tr></thead>
      <tbody>
        {runs.map((r) => {
          const event = (r.data.event ?? {}) as { version?: string; track?: string };
          return (
            <tr key={r.id}>
              <td><Link to={`/runs/${r.id}`}>{r.id}</Link></td>
              <td>{r.service ?? "-"}</td>
              <td>{event.version ?? "-"} <Track track={event.track} /></td>
              <td><Badge value={r.status} />{showProgress && <> {progress(r)}</>}</td>
              <td>{ago(r.started_at)}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
