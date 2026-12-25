/**
 * Call the backend from a proxy route. Reads are tried twice, because a kept-alive connection
 * may have been closed by the other side. Writes are not: the first try may have gone through.
 */
export async function fetchBackend(url: string, init: RequestInit): Promise<Response | null> {
  const tries = init.method === "GET" || init.method === "HEAD" ? 2 : 1;
  for (let i = 0; i < tries; i++) {
    try {
      return await fetch(url, init);
    } catch (err) {
      console.error(`Backend request failed: ${init.method} ${new URL(url).pathname}`, err);
    }
  }
  return null;
}
