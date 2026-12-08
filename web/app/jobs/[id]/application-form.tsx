"use client";

import { useState } from "react";
import { recordApplication } from "../../actions";
import { cvs, type CvId } from "../../../lib/application";

export function ApplicationForm({ id, recommended, drafts }: {
  id: string;
  recommended: CvId;
  drafts: Record<CvId, string>;
}) {
  const [cv, setCv] = useState(recommended);
  const [edited, setEdited] = useState<Partial<Record<CvId, string>>>({});
  return (
    <form id="record-application" className="application-form" action={recordApplication}>
      <input type="hidden" name="id" value={id} />
      <label>CV used
        <select name="cv" value={cv} onChange={(event) => setCv(event.target.value as CvId)}>
          {Object.entries(cvs).map(([key, name]) => <option key={key} value={key}>{name}</option>)}
        </select>
      </label>
      <label>Cover note
        <textarea name="cover" rows={10} maxLength={4000} value={edited[cv] ?? drafts[cv]}
          onChange={(event) => setEdited({ ...edited, [cv]: event.target.value })} />
      </label>
      <button type="submit">Record as applied</button>
    </form>
  );
}
