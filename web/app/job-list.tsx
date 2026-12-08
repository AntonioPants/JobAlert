"use client";

import { useEffect, useState } from "react";
import { isStatus, matchesStatus, sourceLabel, type JobRow, type Status } from "../lib/jobs";

const STORAGE_KEY = "job-alerts:statuses";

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

export function JobList({ jobs, filter }: { jobs: JobRow[]; filter: string }) {
  const [statuses, setStatuses] = useState<Record<string, Status>>({});
  const [storageError, setStorageError] = useState(false);

  useEffect(() => {
    try {
      const stored: unknown = JSON.parse(localStorage.getItem(STORAGE_KEY) ?? "{}");
      if (stored && typeof stored === "object") {
        setStatuses(Object.fromEntries(
          Object.entries(stored).filter((entry): entry is [string, Status] => isStatus(entry[1])),
        ));
      }
    } catch {
      setStorageError(true);
    }
  }, []);

  function updateStatus(id: string, status: Status) {
    const next = { ...statuses, [id]: status };
    setStatuses(next);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
      setStorageError(false);
    } catch {
      setStorageError(true);
    }
  }

  const visibleJobs = jobs
    .map((job) => ({ ...job, status: statuses[job.id] ?? job.status }))
    .filter((job) => matchesStatus(job.status, filter));

  return (
    <>
      {storageError && <p role="status">Browser storage is unavailable or unreadable. Status changes may be lost when you reload.</p>}
      <p className="count">{visibleJobs.length} jobs</p>

      <ul className="jobs">
        {visibleJobs.map((job) => (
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
                <button key={a.status} type="button" onClick={() => updateStatus(job.id, a.status)}>
                  {a.label}
                </button>
              ))}
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}
