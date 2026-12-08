import { Pool } from "pg";
import type { CvId, Posting, Stage } from "./application";

import { buildJobsQuery, type Filters, type JobRow } from "./jobs";

// One pool per server process (reused across hot reloads in dev).
const globalForPool = globalThis as unknown as { jobsPool?: Pool };

function pool(): Pool {
  if (!globalForPool.jobsPool) {
    const connectionString = process.env.DATABASE_URL;
    if (!connectionString) throw new Error("DATABASE_URL is not set");
    globalForPool.jobsPool = new Pool({
      connectionString,
      max: 3,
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

export async function findPosting(id: string): Promise<(Posting & { company: string; url: string }) | undefined> {
  const { rows } = await pool().query<Posting & { company: string; url: string }>(
    `SELECT title, company, url, language, employment_type, location, description, match_reasons
       FROM jobs WHERE id = $1 AND duplicate_of IS NULL`, [id],
  );
  return rows[0];
}

export async function saveFeedback(id: string, status: "saved" | "dismissed") {
  await pool().query(
    `INSERT INTO job_feedback(job_id, status)
       SELECT id, $2 FROM jobs WHERE id = $1 AND duplicate_of IS NULL
       ON CONFLICT (job_id) DO UPDATE SET status = EXCLUDED.status, updated_at = now()
       WHERE job_feedback.status <> EXCLUDED.status`, [id, status],
  );
}

export async function markApplied(id: string, cv: CvId, cover: string) {
  await pool().query(
    `WITH recorded AS (
       INSERT INTO applications(job_id, cv_id, cover_note)
       SELECT id, $2, $3 FROM jobs WHERE id = $1 AND duplicate_of IS NULL
       ON CONFLICT (job_id) DO UPDATE SET cv_id = EXCLUDED.cv_id, cover_note = EXCLUDED.cover_note
       RETURNING job_id
     )
     INSERT INTO job_feedback(job_id, status)
       SELECT job_id, 'applied' FROM recorded
       ON CONFLICT (job_id) DO UPDATE SET status = EXCLUDED.status, updated_at = now()
       WHERE job_feedback.status <> EXCLUDED.status`, [id, cv, cover],
  );
}

export async function setApplicationStage(id: string, stage: Stage) {
  await pool().query("UPDATE applications SET stage = $2 WHERE job_id = $1", [id, stage]);
}

export async function listApplications() {
  const { rows } = await pool().query<{
    job_id: string; title: string; company: string; stage: Stage;
    applied_at: Date; cv_id: CvId; cover_note: string;
  }>(
    `SELECT a.*, j.title, j.company FROM applications AS a
       JOIN jobs AS j ON j.id = a.job_id ORDER BY applied_at DESC`,
  );
  return rows;
}
