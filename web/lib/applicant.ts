import { readFile } from "node:fs/promises";
import { resolve } from "node:path";
import { parse } from "yaml";
import { cvs, type Applicant, type CvId } from "./application";

export async function loadApplicant(): Promise<Applicant | null> {
  const file = process.env.APPLICANT_CONFIG_PATH ?? resolve(process.cwd(), "../config/applicant.yaml");
  try {
    const raw = process.env.APPLICANT_CONFIG_YAML || await readFile(/* turbopackIgnore: true */ file, "utf8");
    const result = parse(raw);
    const required = ["start_date", "available_until", "hours", "student_pay", "standard_pay", "commute"];
    if (!result || required.some((key) => typeof result[key] !== "string" || !result[key].trim())) return null;
    const cv_facts: Applicant["cv_facts"] = {};
    for (const id of Object.keys(cvs) as CvId[]) {
      const localized: Partial<Record<"de" | "en", string[]>> = {};
      for (const language of ["de", "en"] as const) {
        const statements: unknown = result.cv_facts?.[id]?.[language];
        if (Array.isArray(statements)) localized[language] = statements.filter((text): text is string => typeof text === "string");
      }
      cv_facts[id] = localized;
    }
    return {
      ...Object.fromEntries(required.map((key) => [key, result[key]])),
      study_en: typeof result.study_en === "string" ? result.study_en : undefined,
      study_de: typeof result.study_de === "string" ? result.study_de : undefined,
      cv_facts,
    } as Applicant;
  } catch {
    return null;
  }
}
