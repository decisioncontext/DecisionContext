"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api";
import type { MediaToken } from "@/lib/types";
import { useLiveKitCall } from "@/lib/useLiveKitCall";
import { useMeshCall, type CallApi } from "@/lib/useMeshCall";

export type CallProvider = "livekit" | "mesh" | "pending";

/**
 * Picks the call transport the backend offers for this room: the LiveKit SFU
 * when a media server is configured, otherwise the peer-to-peer mesh.
 */
export function useRoomCall(
  roomId: string,
  actorOverride: string | null
): CallApi & { provider: CallProvider } {
  const [media, setMedia] = useState<MediaToken | null>(null);

  useEffect(() => {
    let cancelled = false;
    setMedia(null);
    api
      .getMediaToken(actorOverride, roomId)
      .then((m) => !cancelled && setMedia(m))
      // Older backend or transient error: the mesh still works without a token.
      .catch(() => !cancelled && setMedia({ provider: "mesh", room_name: roomId, url: null, token: null }));
    return () => {
      cancelled = true;
    };
  }, [roomId, actorOverride]);

  const useLk = media?.provider === "livekit" && Boolean(media.url && media.token);
  const lk = useLiveKitCall(useLk ? { url: media!.url!, token: media!.token! } : null);
  const mesh = useMeshCall(
    roomId,
    actorOverride,
    media?.provider === "mesh",
    media?.ice_servers ?? null
  );

  const provider: CallProvider = !media ? "pending" : useLk ? "livekit" : "mesh";
  return { ...(useLk ? lk : mesh), provider };
}
