import type { Metadata } from "next";

import { Banner, PageHeader, Panel, StatusBadge } from "@/components/ui";
import shell from "@/components/shell.module.css";
import { fetchApiStatus } from "@/lib/api";
import { messages } from "@/lib/messages";

export const metadata: Metadata = { title: "Trạng thái hệ thống" };

// Rendered per request: status must never be served from a cache.
export const dynamic = "force-dynamic";

export default async function StatusPage() {
  const status = await fetchApiStatus(process.env.API_INTERNAL_URL);
  const checks =
    status.kind === "ready" || status.kind === "not_ready"
      ? Object.entries(status.readiness.checks)
      : [];
  const ready = status.kind === "ready";

  return (
    <main id="noi-dung" className={shell.main}>
      <PageHeader overline="Hệ thống" title={messages.title} description={messages.tagline} />
      <div style={{ display: "grid", gap: 24 }}>
        <Banner tone="info" title="Ghi chú">
          {messages.devNotice}
        </Banner>
        <Panel title={messages.apiHeading} id="api-status">
          <p data-testid="api-status" data-status={status.kind}>
            <StatusBadge
              meta={{
                label: messages.status[status.kind],
                tone: ready ? "success" : status.kind === "not_ready" ? "warning" : "error",
                icon: ready ? "check" : "alert",
              }}
            />
          </p>
          {checks.length > 0 && (
            <ul style={{ display: "grid", gap: 8, marginTop: 16 }}>
              {checks.map(([name, value]) => (
                <li key={name}>
                  {messages.components[name] ?? name}: {messages.check[value]}
                </li>
              ))}
            </ul>
          )}
        </Panel>
      </div>
    </main>
  );
}
