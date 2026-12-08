import { describe, expect, it } from "vitest";
import {
  commuteWarnings, coverNote, formAnswers, limitAnswer, needsFollowUp, pickCv,
  type Applicant, type Posting,
} from "./application";

const applicant: Applicant = {
  start_date: "07.02.2030",
  available_until: "31.07.2031",
  hours: "10 Stunden pro Woche.",
  student_pay: "16 € brutto pro Stunde.",
  standard_pay: "Ihr üblicher Stundenlohn.",
  commute: "Ich fahre mit Bus oder Bahn.",
  study_en: "I study computing.",
  study_de: "Ich studiere Informatik.",
};

const job: Posting = {
  title: "Working Student Data",
  language: "en",
  employment_type: "werkstudent",
  location: "Example town",
  description: "We require French, Spanish, a car and five years of cloud architecture experience.",
  match_reasons: [],
};

describe("CV recommendations", () => {
  it.each([
    [{}, "it_en"],
    [{ language: "de" }, "it_de"],
    [{ title: "Tutor", employment_type: "nachhilfe" }, "tutor"],
    [{ title: "Hotel reception", employment_type: "teilzeit" }, "service"],
    [{ title: "Lager Minijob", language: null }, "service"],
    [{ title: "Verkäuferin", employment_type: "teilzeit" }, "service"],
  ])("picks the relevant CV for %o", (overrides, expected) => {
    expect(pickCv({ ...job, ...overrides }).id).toBe(expected);
  });
});

describe("application text", () => {
  it("uses only the applicant facts, even when the posting asks for extra qualifications", () => {
    const english = coverNote(job, applicant, "it_en");
    const german = coverNote({ ...job, language: "de" }, applicant, "it_de");
    expect(english).toContain("I study computing.");
    expect(english).toContain("2030-02-07");
    expect(german).toContain("Ich studiere Informatik.");
    expect(german).toContain("ich möchte mich für die Stelle bewerben.");
    expect(german).toContain("07.02.2030");
    for (const note of [english, german]) {
      expect(note).not.toMatch(/french|spanish|französisch|spanisch|\bcar\b|\bpkw\b|cloud architecture|five years/i);
      expect(note.trim().split(/\s+/).length).toBeLessThanOrEqual(150);
    }
  });

  it("caps long approved notes at 150 words", () => {
    const note = coverNote(job, { ...applicant, study_en: "computing. ".repeat(170) }, "it_en");
    expect(note.trim().split(/\s+/)).toHaveLength(150);
  });

  it("uses verified statements only from the selected CV and posting language", () => {
    const withCvFacts: Applicant = {
      ...applicant,
      cv_facts: {
        it_en: { en: ["I built a course website."], de: ["Ich habe eine Webseite gebaut."] },
        tutor: { en: ["I tutored algebra."] },
      },
    };
    const note = coverNote(job, withCvFacts, "it_en");
    expect(note).toContain("I built a course website.");
    expect(note).not.toMatch(/Webseite|algebra/);
  });

  it("uses the applicable pay and respects each character limit", () => {
    expect(formAnswers(job, applicant)[3][1]).toBe(applicant.student_pay);
    expect(formAnswers({ ...job, employment_type: "aushilfe" }, applicant)[3][1]).toBe(applicant.standard_pay);
    for (const [, answer] of formAnswers(job, applicant)) {
      expect(limitAnswer(answer, 8).length).toBeLessThanOrEqual(8);
      expect(limitAnswer(answer, 0)).toBe("");
    }
    expect(limitAnswer("\u{1F600} test", 1)).toBe("");
  });
});

it("flags an early shift and unconfirmed commute but ignores a 17:00 start", () => {
  expect(commuteWarnings({ ...job, description: "Arbeitsbeginn: 06:30 Uhr" })).toHaveLength(2);
  expect(commuteWarnings({ ...job, description: "Schicht ab 17:00 Uhr", match_reasons: ["fully remote"] })).toEqual([]);
  expect(commuteWarnings({ ...job, description: "Shift starts at 5:30 p.m.", match_reasons: ["fully remote"] })).toEqual([]);
  expect(commuteWarnings({ ...job, title: "Frühschicht", description: "" })[0]).toMatch(/Early shifts/);
  expect(commuteWarnings({ ...job, location: "Gewerbegebiet ohne ÖPNV", description: "" })[0]).toMatch(/limited public transport/);
});

it("shows a reminder after 14 days while awaiting a reply", () => {
  const applied = new Date("2030-01-01T10:00:00Z");
  const due = new Date("2030-01-15T10:00:00Z");
  expect(needsFollowUp("applied", applied, new Date("2030-01-15T09:59:59Z"))).toBe(false);
  expect(needsFollowUp("applied", applied, due)).toBe(true);
  expect(needsFollowUp("interview", applied, due)).toBe(false);
});
