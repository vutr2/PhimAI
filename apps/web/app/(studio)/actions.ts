"use server";

// Server actions for the Studio. Every action re-validates its input on the server and re-derives
// identity, prices and state from the data source; nothing from the browser is trusted beyond
// "which object and which choice". Errors are mapped to Vietnamese messages, never raw detail.
import { revalidatePath } from "next/cache";
import { redirect } from "next/navigation";

import { actionErrorMessage } from "@/lib/studio/labels";
import { IDEA_MAX, IDEA_MIN, NOTE_MAX, TITLE_MAX, UPLOAD_EXTENSIONS } from "@/lib/studio/limits";
import { projectPath, isValidId } from "@/lib/studio/routes";
import { getAuthorizedDataSource } from "@/lib/studio/authorized";
import type { NewProjectInput } from "@/lib/studio/source";
import type {
  ActionErrorCode,
  ActionResult,
  ConsentSettings,
  DialogueLine,
  RevisionChange,
} from "@/lib/studio/types";

export interface FormState {
  error: string | null;
  code: ActionErrorCode | null;
  fieldErrors?: Record<string, string>;
  saved?: boolean;
}

const OK: FormState = { error: null, code: null };

function fail(code: ActionErrorCode, fieldErrors?: Record<string, string>): FormState {
  return { error: actionErrorMessage[code], code, fieldErrors };
}

function text(form: FormData, key: string): string {
  const value = form.get(key);
  return typeof value === "string" ? value : "";
}

// Every action re-checks identity (redirects to sign-in when the session is gone) before reading
// or changing anything.
async function source() {
  const s = await getAuthorizedDataSource();
  if (!s) throw new Error("Studio data source is not configured");
  return s;
}

function afterMutation(result: ActionResult<unknown>, onOk: () => never): FormState {
  if (!result.ok) return fail(result.code);
  onOk();
}

// ------------------------------------------------------------------ create


export async function createProjectAction(_prev: FormState, form: FormData): Promise<FormState> {
  const fieldErrors: Record<string, string> = {};
  const sourceKind = text(form, "source") === "upload" ? "upload" : "idea";
  const title = text(form, "title").trim().slice(0, TITLE_MAX);
  const idea = text(form, "idea").trim();
  const uploadName = text(form, "uploadName").trim();
  const aspect = text(form, "aspectRatio");
  const style = text(form, "style");
  const target = Number(text(form, "targetSeconds"));

  if (sourceKind === "idea" && (idea.length < IDEA_MIN || idea.length > IDEA_MAX)) {
    fieldErrors.idea = `Ý tưởng cần từ ${IDEA_MIN} đến ${IDEA_MAX} ký tự.`;
  }
  if (
    sourceKind === "upload" &&
    (!uploadName ||
      uploadName.length > 200 ||
      !UPLOAD_EXTENSIONS.some((ext) => uploadName.toLowerCase().endsWith(ext)))
  ) {
    fieldErrors.upload = "Hãy chọn một tệp .txt, .md, .docx hoặc .pdf hợp lệ.";
  }
  if (aspect !== "9:16" && aspect !== "16:9") fieldErrors.aspectRatio = "Chọn tỉ lệ khung hình.";
  if (style !== "story" && style !== "animation") fieldErrors.style = "Chọn phong cách.";
  if (!Number.isInteger(target) || target < 30 || target > 60 || target % 5 !== 0) {
    fieldErrors.targetSeconds = "Thời lượng từ 30 đến 60 giây.";
  }
  if (Object.keys(fieldErrors).length > 0) return fail("invalid_input", fieldErrors);

  const input: NewProjectInput = {
    title,
    source: sourceKind,
    idea,
    uploadName: sourceKind === "upload" ? uploadName : null,
    aspectRatio: aspect as NewProjectInput["aspectRatio"],
    targetSeconds: target,
    style: style as NewProjectInput["style"],
    subtitles: form.get("subtitles") === "on",
    voice: form.get("voice") === "on",
  };
  const result = await (await source()).createProject(input);
  if (!result.ok) return fail(result.code);
  revalidatePath("/studio");
  redirect(projectPath(result.value.projectId, "tien-ky"));
}

// --------------------------------------------------------- plan and quote

export async function startDraftAction(_prev: FormState, form: FormData): Promise<FormState> {
  const projectId = form.get("projectId");
  if (!isValidId(projectId)) return fail("invalid_input");
  const result = await (await source()).startDraft(projectId);
  return afterMutation(result, () => redirect(projectPath(projectId, "tien-ky")));
}

export async function requestRewriteAction(_prev: FormState, form: FormData): Promise<FormState> {
  const projectId = form.get("projectId");
  const note = text(form, "note").trim();
  if (!isValidId(projectId)) return fail("invalid_input");
  if (note.length > NOTE_MAX) {
    return fail("invalid_input", { note: `Ghi chú tối đa ${NOTE_MAX} ký tự.` });
  }
  const result = await (await source()).requestRewrite(projectId, note);
  return afterMutation(result, () => redirect(projectPath(projectId, "tien-ky")));
}

export async function refreshQuoteAction(_prev: FormState, form: FormData): Promise<FormState> {
  const projectId = form.get("projectId");
  if (!isValidId(projectId)) return fail("invalid_input");
  const result = await (await source()).refreshQuote(projectId);
  if (!result.ok) return fail(result.code);
  revalidatePath(projectPath(projectId, "bao-gia"));
  return OK;
}

export async function approveQuoteAction(_prev: FormState, form: FormData): Promise<FormState> {
  const projectId = form.get("projectId");
  const quoteId = form.get("quoteId");
  const planVersion = Number(text(form, "planVersion"));
  if (!isValidId(projectId) || !isValidId(quoteId) || !Number.isInteger(planVersion)) {
    return fail("invalid_input");
  }
  const result = await (await source()).approveQuote(projectId, quoteId, planVersion);
  if (!result.ok) {
    revalidatePath(projectPath(projectId, "bao-gia"));
    return fail(result.code);
  }
  redirect(projectPath(projectId, "san-xuat"));
}

export async function cancelProjectAction(_prev: FormState, form: FormData): Promise<FormState> {
  const projectId = form.get("projectId");
  if (!isValidId(projectId)) return fail("invalid_input");
  const result = await (await source()).cancelRun(projectId);
  if (!result.ok) return fail(result.code);
  revalidatePath("/studio");
  revalidatePath(projectPath(projectId), "layout");
  return OK;
}

// -------------------------------------------------------------- production

export async function resolveReviewAction(_prev: FormState, form: FormData): Promise<FormState> {
  const projectId = form.get("projectId");
  const decision = text(form, "decision");
  if (!isValidId(projectId) || (decision !== "retry" && decision !== "accept")) {
    return fail("invalid_input");
  }
  const result = await (await source()).resolveReview(projectId, decision);
  if (!result.ok) return fail(result.code);
  revalidatePath(projectPath(projectId), "layout");
  return OK;
}

// --------------------------------------------------------------- revision

function parseChange(form: FormData): RevisionChange | null {
  const kind = text(form, "kind");
  const sceneIndex = Number(text(form, "sceneIndex"));
  switch (kind) {
    case "dialogue": {
      const speakers = form.getAll("speaker");
      const lines = form.getAll("line");
      if (!Number.isInteger(sceneIndex) || speakers.length !== lines.length) return null;
      const parsed: DialogueLine[] = [];
      for (let i = 0; i < lines.length; i++) {
        const speaker = speakers[i];
        const line = lines[i];
        if (typeof speaker !== "string" || typeof line !== "string") return null;
        parsed.push({ speaker: speaker.slice(0, 60), text: line.trim() });
      }
      return { kind, sceneIndex, lines: parsed };
    }
    case "appearance": {
      const characterId = text(form, "characterId");
      if (!isValidId(characterId)) return null;
      return { kind, characterId, appearance: text(form, "appearance").trim() };
    }
    case "reorder": {
      const order = text(form, "order")
        .split(",")
        .map((v) => Number(v));
      if (order.some((n) => !Number.isInteger(n))) return null;
      return { kind, order };
    }
    case "regenerate":
      return Number.isInteger(sceneIndex) ? { kind, sceneIndex } : null;
    default:
      return null;
  }
}

export async function approveRevisionAction(_prev: FormState, form: FormData): Promise<FormState> {
  const projectId = form.get("projectId");
  const expectedTotal = Number(text(form, "expectedTotal"));
  const change = parseChange(form);
  if (!isValidId(projectId) || !change || !Number.isInteger(expectedTotal)) {
    return fail("invalid_input");
  }
  const result = await (await source()).approveRevision(projectId, change, expectedTotal);
  return afterMutation(result, () => redirect(projectPath(projectId, "san-xuat")));
}

// ------------------------------------------------------------------ delete

export async function deleteProjectAction(_prev: FormState, form: FormData): Promise<FormState> {
  const projectId = form.get("projectId");
  if (!isValidId(projectId)) return fail("invalid_input");
  const project = await (await source()).getProject(projectId);
  if (!project) return fail("not_found");
  if (text(form, "confirmTitle").trim() !== project.title) {
    return fail("invalid_input", { confirmTitle: "Tên dự án nhập vào chưa khớp." });
  }
  const result = await (await source()).deleteProject(projectId);
  if (!result.ok) return fail(result.code);
  revalidatePath("/studio");
  redirect("/studio?da-xoa=1");
}

// -------------------------------------------------------------- payments

export async function createOrderAction(_prev: FormState, form: FormData): Promise<FormState> {
  const packageId = form.get("packageId");
  if (!isValidId(packageId)) return fail("invalid_input");
  const result = await (await source()).createOrder(packageId);
  if (!result.ok) return fail(result.code);
  redirect(`/credit/don/${encodeURIComponent(result.value.orderId)}`);
}

export async function markTransferredAction(_prev: FormState, form: FormData): Promise<FormState> {
  const orderId = form.get("orderId");
  if (!isValidId(orderId)) return fail("invalid_input");
  const result = await (await source()).markTransferred(orderId);
  if (!result.ok) return fail(result.code);
  revalidatePath(`/credit/don/${orderId}`);
  return OK;
}

/** Local/test only: stands in for a verified IPN callback. Absent on real data sources. */
export async function simulateIpnAction(_prev: FormState, form: FormData): Promise<FormState> {
  const orderId = form.get("orderId");
  const outcome = text(form, "outcome");
  const s = await source();
  if (!s.simulateIpn) return fail("invalid_state");
  if (!isValidId(orderId) || (outcome !== "paid" && outcome !== "failed")) {
    return fail("invalid_input");
  }
  const result = await s.simulateIpn(orderId, outcome);
  if (!result.ok) return fail(result.code);
  revalidatePath("/", "layout");
  return OK;
}

// -------------------------------------------------------------- settings

export async function saveConsentAction(_prev: FormState, form: FormData): Promise<FormState> {
  const consent: ConsentSettings = {
    voiceProcessing: form.get("voiceProcessing") === "on",
    imageReferences: form.get("imageReferences") === "on",
  };
  const result = await (await source()).setConsent(consent);
  if (!result.ok) return fail(result.code);
  revalidatePath("/cai-dat");
  return { ...OK, saved: true };
}
