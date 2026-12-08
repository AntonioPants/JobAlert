import Link from "next/link";
import { updateStage } from "../actions";
import { cvs, needsFollowUp, stages } from "../../lib/application";
import { listApplications } from "../../lib/db";

export const dynamic = "force-dynamic";

export default async function ApplicationsPage() {
  const applications = await listApplications();
  return <main>
    <Link href="/">Job alerts</Link>
    <h1>Applications</h1>
    {!applications.length && <p>No applications recorded yet.</p>}
    <ul className="jobs">
      {applications.map((application) => <li key={application.job_id}>
        <h2><Link href={`/jobs/${application.job_id}`}>{application.title}</Link></h2>
        <p>{application.company} · Applied {application.applied_at.toLocaleDateString("de-DE", { timeZone: "Europe/Berlin" })}</p>
        <p>{cvs[application.cv_id]}</p>
        {needsFollowUp(application.stage, application.applied_at) && <p role="status">Follow up if you still haven’t had a reply.</p>}
        <details><summary>Cover note sent</summary><p style={{ whiteSpace: "pre-wrap" }}>{application.cover_note || "No cover note recorded."}</p></details>
        <form action={updateStage}>
          <input type="hidden" name="id" value={application.job_id} />
          <label>Status
            <select name="stage" defaultValue={application.stage}>
              {stages.map((stage) => <option key={stage} value={stage}>{stage[0].toUpperCase() + stage.slice(1)}</option>)}
            </select>
          </label>
          <button type="submit">Update status</button>
        </form>
      </li>)}
    </ul>
  </main>;
}
