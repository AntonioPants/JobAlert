"use server";

import { revalidatePath } from "next/cache";

import { setStatus } from "../lib/db";

// Saved / Applied / Dismissed buttons. Only the status column is ever written.
export async function updateStatus(formData: FormData): Promise<void> {
  const id = String(formData.get("id") ?? "");
  const status = String(formData.get("status") ?? "");
  await setStatus(id, status);
  revalidatePath("/");
}
