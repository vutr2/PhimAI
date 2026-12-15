// Server-sent progress for one project's run (preproduction or production).
//
// Mock-backed for now: it polls the mock store and emits a snapshot whenever it changes. When the
// API exists (P03/P10) this handler proxies GET /v1/runs/{id}/events with the user's session, so the
// browser keeps talking to its own origin (CSP connect-src 'self', no token in the URL).
// Bounded lifetime: the stream closes after MAX_LIFETIME_MS and EventSource reconnects, which
// re-runs authorization on every reconnect (handouts §4).
import { getAccount } from "@/lib/auth/account";
import { getViewer } from "@/lib/auth/session";
import { isValidId } from "@/lib/studio/routes";
import { getStudioDataSource } from "@/lib/studio/source";

export const dynamic = "force-dynamic";

const POLL_MS = 500;
const HEARTBEAT_MS = 15_000;
const MAX_LIFETIME_MS = 120_000;

type Kind = "tien-ky" | "san-xuat";

export async function GET(
  request: Request,
  { params }: { params: Promise<{ projectId: string }> },
) {
  // Checked on every (re)connect, independent of proxy.ts.
  if (!(await getViewer())) {
    return Response.json(
      { error: { code: "unauthenticated", message: "Authentication required." } },
      { status: 401, headers: { "Cache-Control": "no-store" } },
    );
  }
  // The API is the authority: a session it refuses gets no stream (checked on every reconnect).
  const account = await getAccount();
  if (account.kind === "unauthenticated" || account.kind === "forbidden") {
    const status = account.kind === "forbidden" ? 403 : 401;
    const code = account.kind === "forbidden" ? "forbidden" : "unauthenticated";
    return Response.json(
      { error: { code, message: status === 403 ? "Forbidden." : "Authentication required." } },
      { status, headers: { "Cache-Control": "no-store" } },
    );
  }
  const { projectId } = await params;
  const kind = new URL(request.url).searchParams.get("loai") as Kind | null;
  const source = getStudioDataSource();
  // Same 404 for "no source", "unknown project" and "not yours": no enumeration.
  if (!source || !isValidId(projectId) || (kind !== "tien-ky" && kind !== "san-xuat")) {
    return new Response("Not found", { status: 404, headers: { "Cache-Control": "no-store" } });
  }
  if (!(await source.getProject(projectId))) {
    return new Response("Not found", { status: 404, headers: { "Cache-Control": "no-store" } });
  }

  const read = async () => {
    if (kind === "tien-ky") {
      const pre = await source.getPreproduction(projectId);
      return pre ? { data: pre, done: pre.finished } : null;
    }
    const run = await source.getProduction(projectId);
    if (!run) return null;
    const done = !["running", "rendering"].includes(run.state);
    return { data: run, done };
  };

  const encoder = new TextEncoder();
  let timer: ReturnType<typeof setInterval> | undefined;
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      const opened = Date.now();
      let lastPayload = "";
      let lastBeat = opened;
      let sequence = 0;
      let closed = false;
      const close = () => {
        if (closed) return;
        closed = true;
        clearInterval(timer);
        try {
          controller.close();
        } catch {
          // Already cancelled by the client; nothing left to close.
        }
      };
      const send = (chunk: string) => {
        if (closed) return;
        try {
          controller.enqueue(encoder.encode(chunk));
        } catch {
          close();
        }
      };
      const step = async () => {
        if (closed) return;
        try {
          const snapshot = await read();
          if (!snapshot) {
            send("event: gone\ndata: {}\n\n");
            return close();
          }
          const payload = JSON.stringify(snapshot.data);
          if (payload !== lastPayload) {
            lastPayload = payload;
            sequence += 1;
            send(`id: ${sequence}\nevent: snapshot\ndata: ${payload}\n\n`);
          }
          if (snapshot.done) {
            send("event: done\ndata: {}\n\n");
            return close();
          }
          const now = Date.now();
          if (now - lastBeat >= HEARTBEAT_MS) {
            lastBeat = now;
            send(": heartbeat\n\n");
          }
          if (now - opened >= MAX_LIFETIME_MS) close();
        } catch {
          send("event: error\ndata: {}\n\n");
          close();
        }
      };
      send("retry: 2000\n\n");
      void step();
      timer = setInterval(() => void step(), POLL_MS);
      request.signal.addEventListener("abort", close);
    },
    cancel() {
      clearInterval(timer);
    },
  });

  return new Response(stream, {
    headers: {
      "Content-Type": "text/event-stream; charset=utf-8",
      "Cache-Control": "private, no-store, no-transform",
      Connection: "keep-alive",
      "X-Accel-Buffering": "no",
    },
  });
}
