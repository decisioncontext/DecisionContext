import { NextRequest } from "next/server";

/** The largest file the backend accepts, plus the form around it. Keep in step with core/requests.py. */
const MAX_BODY_BYTES = 16 * 1024 * 1024;

/** Reads a request's body, or returns "too large" without keeping more than the limit in memory. */
export async function readBody(req: NextRequest): Promise<Uint8Array<ArrayBuffer> | undefined | "too large"> {
  if (Number(req.headers.get("content-length") || 0) > MAX_BODY_BYTES) return "too large";
  if (!req.body) return undefined;
  const reader = req.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY_BYTES) {
      await reader.cancel();
      return "too large";
    }
    chunks.push(value);
  }
  if (size === 0) return undefined;
  const body = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    body.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return body;
}
