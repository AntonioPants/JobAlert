import { updateStatus } from "./actions";
import { listFacets, listJobs } from "../lib/db";
import { parseFilters, sourceLabel, STATUSES, type JobRow } from "../lib/jobs";

export const dynamic = "force-dynamic";

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

const ACTIONS: { status: JobRow["status"]; label: string }[] = [
  { status: "saved", label: "Save" },
  { status: "applied", label: "Applied" },
  { status: "dismissed", label: "Dismiss" },
];

function formatDate(value: Date | null): string {
  return value ? new Date(value).toLocaleDateString("de-DE") : "–";
}

function scoreClass(score: number | null): string {
  if (score === null) return "score rejected";
  if (score >= 70) return "score high";
  if (score >= 50) return "score mid";
  return "score low";
}

export default async function Page({ searchParams }: Props) {
  const filters = parseFilters(await searchParams);
  let jobs: JobRow[] = [];
  let facets = { types: [] as string[], sources: [] as string[] };
  let error: string | null = null;
  try {
    [jobs, facets] = await Promise.all([listJobs(filters), listFacets()]);
  } catch (e) {
    error = e instanceof Error ? e.message : String(e);
  }

  return (
    <main>
      <h1>Job alerts</h1>
      <form className="filters" method="get">
        <label>
          Type
          <select name="type" defaultValue={filters.type ?? ""}>
            <option value="">all</option>
            {facets.types.map((t) => (
              <option key={t} value={t}>{t}</option>
            ))}
          </select>
        </label>
        <label>
          Source
          <select name="source" defaultValue={filters.source ?? ""}>
            <option value="">all</option>
            {facets.sources.map((s) => (
              <option key={s} value={s}>{sourceLabel(s)}</option>
            ))}
          </select>
        </label>
        <label>
          Status
          <select name="status" defaultValue={filters.status}>
            <option value="open">new + saved</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
            <option value="all">all</option>
          </select>
        </label>
        <label>
          Min score
          <input type="number" name="min" min={0} max={100} defaultValue={filters.minScore ?? ""} />
        </label>
        <label className="check">
          <input type="checkbox" name="rejected" value="1" defaultChecked={filters.showRejected} />
          show filtered-out
        </label>
        <button type="submit">Filter</button>
      </form>

      {error && <p className="error">Could not load jobs: {error}</p>}
      <p className="count">{jobs.length} jobs</p>

      <ul className="jobs">
        {jobs.map((job) => (
          <li key={job.id} className={`job status-${job.status}`}>
            <div className={scoreClass(job.score)}>{job.score === null ? "–" : Math.round(job.score)}</div>
            <div className="body">
              <a href={job.url} target="_blank" rel="noreferrer" className="title">{job.title}</a>
              <div className="meta">
                {job.company} · {job.location || "?"}
                {job.remote ? " · remote possible" : ""} · {job.employment_type ?? "?"} ·{" "}
                {sourceLabel(job.source)} · found {formatDate(job.fetched_at)}
                {job.notified_at ? " · 📨 sent" : ""}
              </div>
              {job.match_reasons?.length > 0 && (
                <ul className="reasons">
                  {job.match_reasons.slice(0, 5).map((r) => (
                    <li key={r} className={r.startsWith("⚠") ? "warn" : ""}>{r}</li>
                  ))}
                </ul>
              )}
            </div>
            <div className="actions">
              <span className="badge">{job.status}</span>
              {ACTIONS.filter((a) => a.status !== job.status).map((a) => (
                <form key={a.status} action={updateStatus}>
                  <input type="hidden" name="id" value={job.id} />
                  <input type="hidden" name="status" value={a.status} />
                  <button type="submit">{a.label}</button>
                </form>
              ))}
            </div>
          </li>
        ))}
      </ul>
    </main>
  );
}
