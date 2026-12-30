import { api, ApiError } from "./api";

interface Session {
  id: string;
  received_bytes: number;
  chunk_bytes: number;
}

const wait = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    const t = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(t);
      reject(new DOMException("Aborted", "AbortError"));
    });
  });

/** Identifies an interrupted upload of the same file, so it can continue after a reload. */
const resumeKey = (project: string, f: File) => `geotwin-upload:${project}:${f.name}:${f.size}:${f.lastModified}`;

/** Uploads in chunks. Failed chunks are retried from the offset the server confirms. */
export async function uploadFile(
  project: string,
  file: File,
  onProgress: (fraction: number) => void,
  signal?: AbortSignal,
  delay = 1000,
): Promise<string> {
  const base = `/projects/${project}/uploads`;
  const key = resumeKey(project, file);
  let session: Session | null = null;
  const earlier = localStorage.getItem(key);
  if (earlier) session = await api<Session>(`${base}/${earlier}`, { signal }).catch(() => null);
  session ??= await api<Session>(base, { json: { filename: file.name, size_bytes: file.size }, signal });
  localStorage.setItem(key, session.id);
  let at = session.received_bytes;
  let failures = 0;
  while (at < file.size) {
    try {
      const chunk = file.slice(at, at + session.chunk_bytes);
      const s = await api<Session>(`${base}/${session.id}?offset=${at}`, { method: "PUT", body: chunk, signal });
      at = s.received_bytes;
      failures = 0;
      onProgress(at / file.size);
    } catch (e) {
      if ((e as Error).name === "AbortError") throw e;
      const known = e instanceof ApiError ? (e.detail as { received_bytes?: number } | null)?.received_bytes : undefined;
      if (e instanceof ApiError && e.status === 409 && known !== undefined && known !== at) {
        at = known;
        continue;
      }
      const temporary = !(e instanceof ApiError) || e.status === 0 || e.status === 429 || e.status >= 500;
      if (!temporary || ++failures > 5) throw e;
      await wait(delay * 2 ** (failures - 1), signal);
    }
  }
  localStorage.removeItem(key);
  return session.id;
}
