"use client";

import { useEffect, useMemo, useState } from "react";

import { formatTimecode } from "@/lib/studio/format";
import type { AspectRatio, Scene } from "@/lib/studio/types";

import { Icon } from "../icons";
import { Poster } from "../poster";
import studio from "../studio.module.css";
import { Chip } from "../ui";

/**
 * Preview player. With no MP4 in mock mode it plays the storyboard timeline (subtitles, timecode)
 * over the key art. With a real asset it will render <video> from a short-lived URL fetched on
 * demand (never embedded in HTML or logged).
 */
export function StoryboardPlayer({
  seed,
  aspectRatio,
  scenes,
  subtitlesDefault,
}: {
  seed: string;
  aspectRatio: AspectRatio;
  scenes: Scene[];
  subtitlesDefault: boolean;
}) {
  const ends = useMemo(
    () => scenes.map((_, i) => scenes.slice(0, i + 1).reduce((sum, s) => sum + s.seconds, 0)),
    [scenes],
  );
  const duration = ends.at(-1) ?? 0;
  const [playing, setPlaying] = useState(false);
  const [position, setPosition] = useState(0);
  const [subtitles, setSubtitles] = useState(subtitlesDefault);

  useEffect(() => {
    if (!playing) return;
    const id = setInterval(() => {
      setPosition((p) => {
        const next = p + 0.1;
        if (next >= duration) {
          setPlaying(false);
          return 0;
        }
        return next;
      });
    }, 100);
    return () => clearInterval(id);
  }, [playing, duration]);

  const currentIndex = ends.findIndex((end) => position < end);
  const line = scenes[currentIndex]?.dialogue[0];

  return (
    <figure className={studio.player} data-aspect={aspectRatio}>
      <Poster seed={seed} aspectRatio={aspectRatio} className={studio.playerArt} />
      <span className={studio.mockOverlay}>
        <Chip tone="warning" icon="info">
          Xem trước mô phỏng
        </Chip>
      </span>
      <div className={studio.playerOverlay}>
        {subtitles && line && (
          <p className={studio.subtitle} aria-live="off">
            {line.speaker}: {line.text}
          </p>
        )}
        <div className={studio.playerControls}>
          <button
            type="button"
            className={studio.iconButton}
            onClick={() => setPlaying((p) => !p)}
            aria-label={playing ? "Tạm dừng" : "Phát"}
          >
            <Icon name={playing ? "pause" : "play"} size={22} />
          </button>
          <div
            className={studio.scrubber}
            role="progressbar"
            aria-label="Vị trí phát"
            aria-valuemin={0}
            aria-valuemax={Math.round(duration)}
            aria-valuenow={Math.round(position)}
          >
            <div className={studio.scrubberFill} style={{ width: `${(position / duration) * 100}%` }} />
          </div>
          <span className={studio.caption} style={{ fontFamily: "var(--font-mono)" }}>
            {formatTimecode(position)}
          </span>
          <button
            type="button"
            className={studio.iconButton}
            aria-pressed={subtitles}
            onClick={() => setSubtitles((s) => !s)}
            aria-label="Phụ đề"
          >
            <Icon name="subtitles" size={20} />
          </button>
        </div>
      </div>
      <figcaption className="visually-hidden">
        Xem trước phim theo storyboard, {scenes.length} cảnh.
      </figcaption>
    </figure>
  );
}

/**
 * Download goes through an authorized request that returns a short-lived URL (5 minutes), opened
 * immediately and never shown. Mock mode has no MP4 file, so it explains that instead.
 */
export function DownloadButton({ version, available }: { version: number; available: boolean }) {
  const [message, setMessage] = useState<string | null>(null);
  return (
    <div className={studio.stackSm}>
      <button
        type="button"
        className={`${studio.option}`}
        style={{ cursor: "pointer", textAlign: "left" }}
        onClick={() =>
          setMessage(
            available
              ? null
              : "Chế độ mô phỏng chưa có tệp MP4. Khi có dịch vụ dựng phim, nút này tạo liên kết tải riêng tư hết hạn sau 5 phút.",
          )
        }
      >
        <span className={studio.optionTitle}>
          <Icon name="download" size={18} /> Tải MP4 · v{version}
        </span>
        <span className={studio.caption}>Liên kết tải được tạo khi bấm và chỉ dùng được trong 5 phút.</span>
      </button>
      {message && (
        <p className={studio.caption} role="status">
          {message}
        </p>
      )}
    </div>
  );
}
