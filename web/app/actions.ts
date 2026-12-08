"use server";

import { revalidatePath } from "next/cache";
import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { cvs, stages, type CvId, type Stage } from "../lib/application";
import { isAuthorized } from "../lib/auth";
import { markApplied, saveFeedback, setApplicationStage } from "../lib/db";

async function jobId(form: FormData): Promise<string> {
  const request = await headers();
  if (!isAuthorized(request.get("authorization"), process.env.DASHBOARD_PASSWORD)) {
    throw new Error("Unauthorized");
  }
  const id = form.get("id");
  if (typeof id !== "string" || !/^[0-9a-f]{20}$/.test(id)) throw new Error("Invalid job");
  return id;
}

export async function updateFeedback(form: FormData) {
  const id = await jobId(form);
  const status = form.get("status");
  if (status !== "saved" && status !== "dismissed") throw new Error("Invalid feedback");
  await saveFeedback(id, status);
  revalidatePath("/");
}

export async function recordApplication(form: FormData) {
  const id = await jobId(form);
  const cv = form.get("cv");
  const cover = form.get("cover");
  if (typeof cv !== "string" || !Object.hasOwn(cvs, cv) ||
      typeof cover !== "string" || cover.length > 4000) throw new Error("Invalid application");
  await markApplied(id, cv as CvId, cover);
  revalidatePath("/");
  redirect("/applications");
}

export async function updateStage(form: FormData) {
  const id = await jobId(form);
  const stage = form.get("stage");
  if (!(stages as readonly unknown[]).includes(stage)) throw new Error("Invalid stage");
  await setApplicationStage(id, stage as Stage);
  revalidatePath("/applications");
}
