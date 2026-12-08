// Queries for the dashboard. Pure query builders are exported for tests.

export const STATUSES = ["new", "saved", "applied", "dismissed"] as const;
export type Status = (typeof STATUSES)[number];

export type JobRow = {
  id: string;
  source: string;
  title: string;
  company: string;
  location: string;
  remote: boolean | null;
  employment_type: string | null;
  url: string;
  posted_at: Date | null;
  fetched_at: Date;
  score: number | null;
  match_reasons: string[];
  notified_at: Date | null;
  status: Status;
};

export type Filters = {
  type?: string;
  source?: string;
  status?: string; // a status, "open" (new + saved, default) or "all"
  minScore?: number;
  showRejected?: boolean;
};

const SOURCES_EMAIL = "email"; // filter value matching linkedin_email + indeed_email

export function parseFilters(params: Record<string, string | string[] | undefined>): Filters {
  const one = (key: string) => {
    const v = params[key];
    return (Array.isArray(v) ? v[0] : v)?.trim() || undefined;
  };
  const min = Number(one("min"));
  return {
    type: one("type"),
    source: one("source"),
    status: one("status") ?? "open",
    minScore: Number.isFinite(min) && min > 0 ? Math.min(min, 100) : undefined,
    showRejected: one("rejected") === "1",
  };
}

export function buildJobsQuery(filters: Filters, limit = 300): { text: string; values: unknown[] } {
  const where: string[] = ["duplicate_of IS NULL"];
  const values: unknown[] = [];
  const add = (sql: string, value: unknown) => {
    values.push(value);
    where.push(sql.replace("$?", `$${values.length}`));
  };

  if (!filters.showRejected) where.push("score IS NOT NULL");
  if (filters.type) add("employment_type = $?", filters.type);
  if (filters.source === SOURCES_EMAIL) where.push("source LIKE '%\\_email' ESCAPE '\\'");
  else if (filters.source) add("source = $?", filters.source);

  const status = filters.status ?? "open";
  if (status === "open") where.push("status IN ('new', 'saved')");
  else if ((STATUSES as readonly string[]).includes(status)) add("status = $?", status);
  // "all": no status filter

  if (filters.minScore !== undefined) add("score >= $?", filters.minScore);

  values.push(Math.max(1, Math.min(1000, Math.floor(limit))));
  const text =
    "SELECT id, source, title, company, location, remote, employment_type, url, posted_at, " +
    "fetched_at, score, match_reasons, notified_at, status FROM jobs " +
    `WHERE ${where.join(" AND ")} ` +
    `ORDER BY score DESC NULLS LAST, fetched_at DESC LIMIT $${values.length}`;
  return { text, values };
}

export function isStatus(value: unknown): value is Status {
  return typeof value === "string" && (STATUSES as readonly string[]).includes(value);
}

export function buildStatusUpdate(id: string, status: string): { text: string; values: unknown[] } {
  if (!isStatus(status)) throw new Error(`invalid status: ${status}`);
  if (!/^[0-9a-f]{20}$/.test(id)) throw new Error("invalid job id");
  return { text: "UPDATE jobs SET status = $1 WHERE id = $2", values: [status, id] };
}

export function sourceLabel(source: string): string {
  return (
    {
      arbeitsagentur: "Arbeitsagentur",
      sap: "SAP",
      tum: "TUM",
      linkedin_email: "LinkedIn",
      indeed_email: "Indeed",
    } as Record<string, string>
  )[source] ?? source;
}
