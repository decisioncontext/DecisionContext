"use client";

import { useEffect, useRef, useState } from "react";
import { api } from "./api";

export interface RealtimeMessage {
  type: string;
  payload?: Record<string, unknown>;
  timestamp?: string;
  online_actor_ids?: string[];
}

export function getWsBaseUrl(): string {
  if (typeof window === "undefined") return "ws://127.0.0.1:8001";
  const runtimeOverride = (
    window as unknown as { __DECISIONCONTEXT_WS_URL__?: string }
  ).__DECISIONCONTEXT_WS_URL__;
  if (runtimeOverride) {
    return runtimeOverride.replace(/\/ws\/workspace\/?$/, "");
  }
  const explicit = process.env.NEXT_PUBLIC_WS_URL;
  if (explicit) {
    return explicit.replace(/\/ws\/workspace\/?$/, "");
  }
  // Over HTTPS the app sits behind a TLS proxy that also routes /ws/* to the
  // backend (e.g. scripts/lan-share.sh), so use the page's own origin: a direct
  // wss://host:8001 would need its own certificate.
  if (window.location.protocol === "https:") {
    return `wss://${window.location.host}`;
  }
  return `ws://${window.location.hostname}:8001`;
}

export function useRealtime(
  actorId: string,
  onEvent: (msg: RealtimeMessage) => void,
  actorOverride: string | null = null
) {
  const [connected, setConnected] = useState(false);
  const wsRef = useRef<WebSocket | null>(null);
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  useEffect(() => {
    if (!actorId) return;
    let ws: WebSocket | null = null;
    let closed = false;
    let retryTimer: ReturnType<typeof setTimeout> | null = null;
    let pingTimer: ReturnType<typeof setInterval> | null = null;
    let attempt = 0;
    let lastHeard = 0;

    // A connection cut by sleep or a network change can look open for many minutes.
    const checkAlive = () => {
      if (ws?.readyState !== WebSocket.OPEN) return;
      const asked = Date.now();
      const socket = ws;
      socket.send("ping");
      setTimeout(() => {
        if (lastHeard >= asked || ws !== socket || closed) return;
        // close() waits for a reply that will not come, so do not wait for its event.
        socket.onclose = null;
        socket.close();
        dropped(socket);
      }, 10000);
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") checkAlive();
    };

    const scheduleReconnect = () => {
      if (closed) return;
      attempt += 1;
      const delay = Math.min(8000, 800 * Math.pow(1.6, attempt));
      retryTimer = setTimeout(() => {
        void connect();
      }, delay);
    };

    const dropped = (socket: WebSocket) => {
      if (wsRef.current === socket) wsRef.current = null;
      setConnected(false);
      if (pingTimer) {
        clearInterval(pingTimer);
        pingTimer = null;
      }
      scheduleReconnect();
    };

    const connect = async () => {
      if (closed || typeof window === "undefined") return;
      const base = getWsBaseUrl();
      try {
        const { ticket } = await api.createWsTicket(actorOverride, "workspace");
        if (closed) return;
        const qs = new URLSearchParams({ ticket });
        ws = new WebSocket(`${base}/ws/workspace?${qs.toString()}`);
        wsRef.current = ws;
      } catch {
        setConnected(false);
        scheduleReconnect();
        return;
      }

      ws.onopen = () => {
        attempt = 0;
        setConnected(true);
        pingTimer = setInterval(checkAlive, 25000);
      };

      ws.onmessage = (ev) => {
        lastHeard = Date.now();
        if (ev.data === "pong") return;
        try {
          const parsed = JSON.parse(ev.data) as RealtimeMessage;
          onEventRef.current(parsed);
        } catch {
          // ignore non-JSON frames
        }
      };

      const opened = ws;
      ws.onclose = () => dropped(opened);

      ws.onerror = () => {
        ws?.close();
      };
    };

    void connect();
    window.addEventListener("online", checkAlive);
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      closed = true;
      window.removeEventListener("online", checkAlive);
      document.removeEventListener("visibilitychange", onVisible);
      if (pingTimer) clearInterval(pingTimer);
      if (retryTimer) clearTimeout(retryTimer);
      if (wsRef.current === ws) wsRef.current = null;
      ws?.close();
    };
  }, [actorId, actorOverride]);

  const sendJson = (data: Record<string, unknown>) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(data));
    }
  };

  return { connected, sendJson };
}
