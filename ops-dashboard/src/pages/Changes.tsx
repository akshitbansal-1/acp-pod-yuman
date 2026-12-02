import { useInfiniteQuery } from "@tanstack/react-query";
import { useSearchParams } from "react-router";
import { get, type Change } from "../api/client";
import { Empty, Failed, Loading, Track } from "../components/ui";
import { shortTime } from "../format";

const PAGE = 50;

export function Changes() {
  const [params, setParams] = useSearchParams();
  const service = params.get("service") ?? "";
  const kind = params.get("kind") ?? "";
  const q = useInfiniteQuery({
    queryKey: ["changes", service, kind],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) =>
      get<Change[]>("/changes", { service, kind, before: pageParam, limit: PAGE }),
    getNextPageParam: (last) => (last.length === PAGE ? last[last.length - 1].id : undefined),
  });
  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next);
  };
  const rows = q.data?.pages.flat() ?? [];

  return (
    <>
      <h1>Changes</h1>
      <p>
        <label>Service <input value={service} onChange={(e) => set("service", e.target.value)} /></label>{" "}
        <label>Kind{" "}
          <select value={kind} onChange={(e) => set("kind", e.target.value)}>
            <option value="">all</option>
            <option value="deploy">deploy</option>
            <option value="dag_deploy">dag_deploy</option>
            <option value="change">change</option>
          </select>
        </label>
      </p>
      {q.isPending ? <Loading /> : q.error ? <Failed error={q.error} /> : rows.length === 0 ? (
        <Empty plain="No changes recorded." />
      ) : (
        <>
          <table>
            <thead><tr><th>Time</th><th>Kind</th><th>Service</th><th>Track</th><th>Version</th><th>Revision</th><th>Note</th></tr></thead>
            <tbody>
              {rows.map((c) => (
                <tr key={c.id}>
                  <td>{shortTime(c.at)}</td>
                  <td>{c.kind}</td>
                  <td>{c.service ?? "-"}</td>
                  <td><Track track={c.track} /></td>
                  <td>{c.version ?? (c.dag_ids.length ? c.dag_ids.join(", ") : "-")}</td>
                  <td><code>{c.revision?.slice(0, 8) ?? "-"}</code></td>
                  <td>{c.duplicate_of ? `duplicate of #${c.duplicate_of}` : ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {q.hasNextPage && (
            <p><button onClick={() => q.fetchNextPage()} disabled={q.isFetchingNextPage}>Load more</button></p>
          )}
        </>
      )}
    </>
  );
}
