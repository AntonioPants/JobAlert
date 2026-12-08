export type Applicant = {
  start_date: string;
  available_until: string;
  hours: string;
  student_pay: string;
  standard_pay: string;
  commute: string;
  study_en?: string;
  study_de?: string;
  cv_facts?: Partial<Record<CvId, Partial<Record<"en" | "de", string[]>>>>;
};

export type Posting = {
  title: string;
  language: string | null;
  employment_type: string | null;
  location: string;
  description: string;
  match_reasons: string[];
};

export const cvs = {
  it_en: "Antonio Jalandoni CV - Working Student IT EN.pdf",
  it_de: "Antonio Jalandoni Lebenslauf - Werkstudent IT DE.pdf",
  tutor: "Antonio Jalandoni CV - Tutor EN.pdf",
  service: "Antonio Jalandoni Lebenslauf - Aushilfe Minijob DE.pdf",
} as const;

export type CvId = keyof typeof cvs;

export function postingLanguage(job: Posting): "de" | "en" {
  if (job.language === "en" || job.language === "de") return job.language;
  return /\b(working student|student assistant|internship|part[- ]time|tutor)\b/i.test(job.title) ? "en" : "de";
}

export function pickCv(job: Posting): { id: CvId; reason: string } {
  if (job.employment_type === "nachhilfe" || /\b(nachhilfe\w*|tutor(?:ing|in)?|maths tutor)\b/i.test(job.title)) {
    return { id: "tutor", reason: "This posting is for tutoring, which fits the tutoring CV." };
  }
  if (["minijob", "aushilfe"].includes(job.employment_type ?? "") ||
      /\b(minijob|aushilfe\w*|retail|warehouse|hospitality|hotel|restaurant|gastronomie|verk(?:ä|ae)ufer\w*|verkauf|lager\w*)\b/i.test(job.title)) {
    return { id: "service", reason: "The service CV is tailored to retail, hospitality and hourly jobs." };
  }
  return postingLanguage(job) === "en"
    ? { id: "it_en", reason: "The English IT CV fits the language of this posting." }
    : { id: "it_de", reason: "The German IT CV fits the language of this posting." };
}

export function coverNote(job: Posting, applicant: Applicant, cv: CvId): string {
  const de = postingLanguage(job) === "de";
  const opening = de
    ? ["Guten Tag,", "ich möchte mich für die Stelle bewerben.", applicant.study_de ?? ""]
    : ["Hello,", "I would like to apply for the advertised position.", applicant.study_en ?? ""];
  const facts = applicant.cv_facts?.[cv]?.[de ? "de" : "en"] ?? [];
  const closing = de
    ? [`Ich kann ab dem ${applicant.start_date} anfangen. ${applicant.hours}`, "Ich freue mich auf Ihre Antwort.", "Mit freundlichen Grüßen"]
    : [`I can start on ${isoDate(applicant.start_date)}.`, "I look forward to hearing from you.", "Kind regards"];
  const note = [...opening, ...facts, ...closing].filter(Boolean).join("\n\n");
  const words = [...note.matchAll(/\S+/gu)];
  return words.length > 150 ? note.slice(0, words[150].index).trimEnd() : note;
}

function isoDate(date: string): string {
  const [day, month, year] = date.split(".");
  return year ? [year, month, day].join("-") : date;
}

export function formAnswers(job: Posting, applicant: Applicant) {
  return [
    ["Starttermin", applicant.start_date],
    ["Verfügbarkeit", `Ab ${applicant.start_date} bis ${applicant.available_until}.`],
    ["Stunden pro Woche", applicant.hours],
    ["Gehaltsvorstellung", pickCv(job).id === "service" ? applicant.standard_pay : applicant.student_pay],
    ["Pendelbereitschaft", applicant.commute],
    ["Befristung", `Bis ${applicant.available_until} möglich.`],
  ] as const;
}

export function limitAnswer(answer: string, limit: number | undefined): string {
  if (limit === undefined || !Number.isSafeInteger(limit)) return answer;
  let result = "";
  for (const character of answer) {
    if (result.length + character.length > limit) break;
    result += character;
  }
  return result.trimEnd();
}

export function commuteWarnings(job: Posting): string[] {
  const warnings = [];
  const start = /\b(?:ab|um|von|at|from|(?:arbeits)?beginn|start(?:s|ing)?|schichtbeginn|shift)\s*[:=]?\s*0?[0-6](?:[:.][0-5]\d(?:\s*(?:uhr|a\.?m\.?))?|\s*(?:uhr|a\.?m\.?))\b(?!\s*p\.?m\b)/i;
  const earlyShift = /\b(fr(?:ü|ue)hschicht\w*|fr(?:ü|ue)hdienst\w*|early shifts?|early mornings?)\b/i;
  const beforeSeven = /\b(?:vor\s+0?7\s*(?:uhr|:00)|before\s+0?7\s*(?:a\.?m\.?|:00))/i;
  const text = `${job.title}\n${job.description}`;
  if (start.test(text) || beforeSeven.test(text)) {
    warnings.push("The posting mentions a time before 07:00. Check the first train or bus for your shift.");
  } else if (earlyShift.test(text)) {
    warnings.push("Early shifts are mentioned. Ask when they start and check the first train or bus.");
  }
  const limitedTransit = /schlecht.{0,30}(?:öpnv|bus|bahn)|keine?\s+(?:bus|bahn|öpnv)[- ]?anbindung|(?:kein|ohne)\s+öpnv|(?:no|limited) public (?:transport|transit)/i;
  if (limitedTransit.test(`${job.location}\n${text}`)) {
    warnings.push("The posting mentions limited public transport. Check the exact worksite.");
  } else if (!job.match_reasons.some((reason) => /reachable by train|close to home|fully remote/i.test(reason))) {
    warnings.push("No public transport connection is confirmed. Check the exact worksite and shift times.");
  }
  return warnings;
}

export const stages = ["applied", "interview", "offer", "rejected"] as const;
export type Stage = typeof stages[number];

export function needsFollowUp(stage: Stage, appliedAt: Date, now = new Date()): boolean {
  return stage === "applied" && now.getTime() - appliedAt.getTime() >= 14 * 24 * 60 * 60 * 1000;
}
