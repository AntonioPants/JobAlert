import Link from "next/link";
import { JobList } from "./job-list";
import { listFacets, listJobs } from "../lib/db";
import { parseFilters, sourceLabel, STATUSES, type JobRow } from "../lib/jobs";

export const dynamic = "force-dynamic";

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function Page({ searchParams }: Props) {
  const filters = parseFilters(await searchParams);
  let jobs: JobRow[] = [];
  let facets = { types: [] as string[], sources: [] as string[] };
  let error: string | null = null;
  try {
    [jobs, facets] = await Promise.all([listJobs(filters), listFacets()]);
  } catch {
    error = "Check the dashboard database connection and migration."
  }

  return (
    <main>
      <h1>Job alerts</h1>
      <Link href="/applications">Application tracker</Link>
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
      <JobList jobs={jobs} />
    </main>
  );
}
