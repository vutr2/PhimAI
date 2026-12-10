// Input limits shared by forms (hints, counters) and server actions (enforcement).
export const IDEA_MIN = 20;
export const IDEA_MAX = 2000;
export const TITLE_MAX = 120;
export const NOTE_MAX = 1000;
export const UPLOAD_EXTENSIONS = [".txt", ".md", ".docx", ".pdf"] as const;
/** Sample client-side limit for early feedback; the server's limit is authoritative (P02). */
export const UPLOAD_MAX_BYTES = 2 * 1024 * 1024;
