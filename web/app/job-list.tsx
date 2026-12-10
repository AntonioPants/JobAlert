import Link from "next/link";
import { updateFeedback } from "./actions";
import { sourceLabel, type JobRow } from "../lib/jobs";

function formatDate(value: Date | null): string {
  return value ? new Date(value).toLocaleDateString("de-DE") : "–";
}

function scoreClass(score: number | null): string {
  if (score === null) return "score rejected";
  if (score >= 70) return "score high";
  if (score >= 50) return "score mid";
  return "score low";
}

export function JobList({ jobs }: { jobs: JobRow[] }) {
  return (
    <>
      <p className="count">{jobs.length} jobs</p>

      <ul className="jobs">
        {jobs.map((job) => {
          const reasons = job.match_reasons.filter((reason) => !reason.startsWith("\u26a0") && !reason.startsWith("dropped:"));
          const warnings = job.match_reasons.filter((reason) => reason.startsWith("\u26a0") || reason.startsWith("dropped:"));
          return (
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
              <details>
                <summary>Why this matched</summary>
                {reasons.length ? <ul className="reasons">{reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul> : <p>No positive reasons recorded.</p>}
              </details>
              <details>
                <summary>Why the score is lower</summary>
                {warnings.length ? <ul className="reasons">{warnings.map((reason, index) => <li key={index} className="warn">{reason}</li>)}</ul> : <p>No penalties or warnings recorded.</p>}
              </details>
            </div>
            <div className="actions">
              <span className="badge">{job.status}</span>
              <Link href={`/jobs/${job.id}`}>Application helper</Link>
              <Link href={`/jobs/${job.id}#record-application`}>Applied</Link>
              {(["saved", "dismissed"] as const).filter((status) => status !== job.status).map((status) => (
                <form key={status} action={updateFeedback}>
                  <input type="hidden" name="id" value={job.id} />
                  <button name="status" value={status}>{status === "saved" ? "Save" : "Dismiss"}</button>
                </form>
              ))}
            </div>
          </li>
          );
        })}
      </ul>
    </>
  );
}
