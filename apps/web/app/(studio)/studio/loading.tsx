import { Skeleton } from "@/components/ui";

export default function Loading() {
  return (
    <div style={{ display: "grid", gap: 24 }} aria-busy="true" aria-live="polite">
      <span className="visually-hidden">Đang tải…</span>
      <Skeleton width={240} height={14} />
      <Skeleton width="60%" height={40} />
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))", gap: 20 }}>
        {Array.from({ length: 6 }, (_, i) => (
          <Skeleton key={i} height={280} />
        ))}
      </div>
    </div>
  );
}
