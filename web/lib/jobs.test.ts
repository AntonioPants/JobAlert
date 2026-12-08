import { describe, expect, it } from "vitest";

import { isAuthorized } from "./auth";
import { buildJobsQuery, buildStatusUpdate, parseFilters, sourceLabel } from "./jobs";

describe("parseFilters", () => {
  it("defaults to open jobs and ignores junk", () => {
    expect(parseFilters({})).toEqual({
      type: undefined, source: undefined, status: "open", minScore: undefined, showRejected: false,
    });
    expect(parseFilters({ min: "abc", type: " ", rejected: "1" })).toMatchObject({
      minScore: undefined, type: undefined, showRejected: true,
    });
    expect(parseFilters({ min: "250", type: ["werkstudent", "x"] })).toMatchObject({
      minScore: 100, type: "werkstudent",
    });
  });
});

describe("buildJobsQuery", () => {
  it("hides duplicates, rejected and closed jobs by default, best score first", () => {
    const { text, values } = buildJobsQuery({ status: "open" });
    expect(text).toContain("duplicate_of IS NULL");
    expect(text).toContain("score IS NOT NULL");
    expect(text).toContain("status IN ('new', 'saved')");
    expect(text).toContain("ORDER BY score DESC NULLS LAST");
    expect(text).toMatch(/LIMIT \$1$/);
    expect(values).toEqual([300]);
  });

  it("uses numbered parameters for every user value", () => {
    const { text, values } = buildJobsQuery({
      type: "werkstudent", source: "sap", status: "applied", minScore: 60, showRejected: true,
    });
    expect(text).toContain("employment_type = $1");
    expect(text).toContain("source = $2");
    expect(text).toContain("status = $3");
    expect(text).toContain("score >= $4");
    expect(text).toContain("LIMIT $5");
    expect(text).not.toContain("score IS NOT NULL");
    expect(values).toEqual(["werkstudent", "sap", "applied", 60, 300]);
  });

  it("never interpolates an unknown status", () => {
    const { text, values } = buildJobsQuery({ status: "x' OR 1=1 --" });
    expect(text).not.toContain("OR 1=1");
    expect(values).toEqual([300]);
  });

  it("groups LinkedIn and Indeed under 'email'", () => {
    expect(buildJobsQuery({ source: "email" }).text).toContain("source LIKE '%\\_email'");
  });
});

describe("buildStatusUpdate", () => {
  it("only accepts known statuses and job ids", () => {
    expect(buildStatusUpdate("0123456789abcdef0123", "applied")).toEqual({
      text: "UPDATE jobs SET status = $1 WHERE id = $2",
      values: ["applied", "0123456789abcdef0123"],
    });
    expect(() => buildStatusUpdate("0123456789abcdef0123", "deleted")).toThrow();
    expect(() => buildStatusUpdate("1; DROP TABLE jobs", "saved")).toThrow();
  });
});

describe("isAuthorized", () => {
  const header = (user: string, pass: string) => "Basic " + btoa(`${user}:${pass}`);
  it("checks the password and locks when none is configured", () => {
    expect(isAuthorized(header("antonio", "secret"), "secret")).toBe(true);
    expect(isAuthorized(header("anyone", "secret"), "secret")).toBe(true);
    expect(isAuthorized(header("antonio", "wrong"), "secret")).toBe(false);
    expect(isAuthorized(header("antonio", "secret"), undefined)).toBe(false);
    expect(isAuthorized(null, "secret")).toBe(false);
    expect(isAuthorized("Basic !!!notbase64", "secret")).toBe(false);
    expect(isAuthorized(header("a", "pa:ss"), "pa:ss")).toBe(true);
  });
});

describe("sourceLabel", () => {
  it("maps known sources", () => {
    expect(sourceLabel("linkedin_email")).toBe("LinkedIn");
    expect(sourceLabel("custom")).toBe("custom");
  });
});
