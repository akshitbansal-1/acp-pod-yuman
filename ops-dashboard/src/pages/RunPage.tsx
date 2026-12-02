import { Link, useParams } from "react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, get, postFeedback, type RunDetail } from "../api/client";
import { SignalChart } from "../components/SignalChart";
import { Badge, Failed, Loading, Markdown, Track } from "../components/ui";
import ui from "../components/ui.module.css";
import { useEggs } from "../eggs/EggsContext";
import { STREAK_MIN } from "../eggs/eggs";
import { findings, linkEvidence, progress, runEvidence, shortTime, signalSeries } from "../format";
import { NotFound } from "./NotFound";

export function RunPage() {
  const { id = "" } = useParams();
  const q = useQuery({ queryKey: ["run", id], queryFn: () => get<RunDetail>(`/runs/${id}`) });
  if (q.isPending) return <Loading />;
  if (q.error) return q.error instanceof ApiError && q.error.status === 404 ? <NotFound /> : <Failed error={q.error} />;
  return <RunView run={q.data} />;
}

export function RunView({ run }: { run: RunDetail }) {
  const { enabled } = useEggs();
  const event = (run.data.event ?? {}) as { version?: string; track?: string; revision?: string };
  const series = signalSeries(run.rounds);
  const evidence = runEvidence(run.rounds);
  const known = new Set(evidence.map((e) => e.id));
  const failing = (run.data.failing_signals ?? []) as string[];
  const ref = run.profile_ref as { source?: string; path?: string; ref?: string } | null;
  const running = run.status === "pending" || run.status === "running";

  return (
    <>
      <h1>
        {run.playbook} · {run.service ?? "-"} {event.version ?? ""} <Track track={event.track} />{" "}
        <Badge value={run.status} />
        {enabled && run.verdict === "pass" && run.pass_streak >= STREAK_MIN && (
          <span className={ui.streak}> streak {run.pass_streak}</span>
        )}
      </h1>
      <div className={ui.panel}>
        <div className={ui.row}>
          <span>run <code>{run.id}</code></span>
          <span>started {shortTime(run.started_at)}</span>
          <span>finished {shortTime(run.finished_at)}</span>
          {running && <span>{progress(run)}</span>}
          {event.revision && <span>revision <code>{event.revision.slice(0, 8)}</code></span>}
          {ref && <span>profile <code>{ref.source}:{ref.path}@{ref.ref?.slice(0, 8)}</code></span>}
        </div>
        {failing.length > 0 && <p className={ui.fail}>Failing signals: {failing.join(", ")}</p>}
        {typeof run.data.error === "string" && <p className={ui.fail}>Error: {run.data.error}</p>}
      </div>

      {Object.keys(series).length > 0 && (
        <>
          <h2>Signals: pilot vs master</h2>
          <div className={ui.charts}>
            {Object.entries(series).map(([name, points]) => (
              <SignalChart key={name} name={name} points={points} />
            ))}
          </div>
        </>
      )}

      {run.rounds.length > 0 && (
        <>
          <h2>Rounds</h2>
          <table>
            <thead><tr><th>Round</th><th>Time</th><th>Status</th><th>Findings</th></tr></thead>
            <tbody>
              {run.rounds.map((r) => (
                <tr key={r.n}><td>{r.n}</td><td>{shortTime(r.at)}</td><td><Badge value={r.status} /></td><td>{findings(r)}</td></tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {run.notes.length > 0 && (
        <>
          <h2>Notes</h2>
          {run.notes.map((n) => (
            <div key={n.id}>
              <span className={ui.muted}>
                {n.kind} note on <Link to={`/incidents/${n.incident_id}`}>{n.incident_id}</Link>
              </span>
              <Markdown text={linkEvidence(n.markdown, known)} />
            </div>
          ))}
        </>
      )}

      {evidence.length > 0 && (
        <>
          <h2>Evidence</h2>
          <table>
            <thead><tr><th>Id</th><th>Round</th><th>Check</th><th>Summary</th><th>Explore</th></tr></thead>
            <tbody>
              {evidence.map((e) => (
                <tr key={e.id} id={`ev-${e.id}`}>
                  <td><code>{e.id}</code></td>
                  <td>{e.round}</td>
                  <td>{e.check}</td>
                  <td>{e.summary}</td>
                  <td>
                    {e.link && <a href={e.link} target="_blank" rel="noreferrer">explore</a>}{" "}
                    {e.command && <code>{e.command}</code>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {!running && <FeedbackBox run={run} />}
    </>
  );
}

function FeedbackBox({ run }: { run: RunDetail }) {
  const client = useQueryClient();
  const send = useMutation({
    mutationFn: (rating: "up" | "down") => postFeedback(run.id, rating),
    onSuccess: () => client.invalidateQueries({ queryKey: ["run", run.id] }),
  });
  const given = run.feedback.at(-1);
  return (
    <>
      <h2>Feedback</h2>
      <div className={ui.row}>
        <button onClick={() => send.mutate("up")} disabled={send.isPending}>Useful</button>
        <button onClick={() => send.mutate("down")} disabled={send.isPending}>Not useful</button>
        {given && <span className={ui.muted}>last: {given.rating} at {shortTime(given.created_at)}</span>}
        {send.error && <span className={ui.fail}>Could not save feedback</span>}
      </div>
    </>
  );
}
