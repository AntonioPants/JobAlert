import { Pool } from "pg";

import { buildJobsQuery, buildStatusUpdate, type Filters, type JobRow } from "./jobs";

// One pool per server process (reused across hot reloads in dev).
const globalForPool = globalThis as unknown as { jobsPool?: Pool };

function pool(): Pool {
  if (!globalForPool.jobsPool) {
    const connectionString = process.env.DATABASE_URL;
    if (!connectionString) throw new Error("DATABASE_URL is not set");
    globalForPool.jobsPool = new Pool({
      connectionString,
      max: 3,
      ssl: /localhost|127\.0\.0\.1/.test(connectionString) ? undefined : { rejectUnauthorized: false },
    });
  }
  return globalForPool.jobsPool;
}

export async function listJobs(filters: Filters): Promise<JobRow[]> {
  const { text, values } = buildJobsQuery(filters);
  const result = await pool().query<JobRow>(text, values);
  return result.rows;
}

export async function listFacets(): Promise<{ types: string[]; sources: string[] }> {
  const [types, sources] = await Promise.all([
    pool().query<{ v: string }>(
      "SELECT DISTINCT employment_type AS v FROM jobs WHERE employment_type IS NOT NULL ORDER BY 1",
    ),
    pool().query<{ v: string }>("SELECT DISTINCT source AS v FROM jobs ORDER BY 1"),
  ]);
  return { types: types.rows.map((r) => r.v), sources: sources.rows.map((r) => r.v) };
}

export async function setStatus(id: string, status: string): Promise<void> {
  const { text, values } = buildStatusUpdate(id, status);
  await pool().query(text, values);
}
