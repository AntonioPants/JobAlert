import Link from "next/link";
import { notFound } from "next/navigation";
import { ApplicationForm } from "./application-form";
import { FormAnswers } from "./form-answers";
import { commuteWarnings, coverNote, cvs, formAnswers, pickCv, type CvId } from "../../../lib/application";
import { loadApplicant } from "../../../lib/applicant";
import { findPosting } from "../../../lib/db";

export const dynamic = "force-dynamic";

export default async function ApplicationPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[0-9a-f]{20}$/.test(id)) notFound();
  const [job, applicant] = await Promise.all([findPosting(id), loadApplicant()]);
  if (!job) notFound();
  const cv = pickCv(job);
  const warnings = commuteWarnings(job);

  return (
    <main>
      <Link href="/">Job alerts</Link>
      <h1>{job.title}</h1>
      <p>{job.company} · {job.location || "Location unknown"}</p>
      <a href={job.url} rel="noreferrer" target="_blank">Open posting</a>
      <h2>Application helper</h2>
      <p><strong>{cvs[cv.id]}</strong></p>
      <p>{cv.reason}</p>
      {warnings.length > 0 && <ul>{warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul>}
      {applicant ? (
        <>
          <ApplicationForm id={id} recommended={cv.id} drafts={{
            it_en: coverNote(job, applicant, "it_en"),
            it_de: coverNote(job, applicant, "it_de"),
            tutor: coverNote(job, applicant, "tutor"),
            service: coverNote(job, applicant, "service"),
          } satisfies Record<CvId, string>} />
          <FormAnswers answers={formAnswers(job, applicant)} />
        </>
      ) : <p>Add your private applicant configuration to generate drafts and form answers.</p>}
    </main>
  );
}
