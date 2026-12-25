"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "@/lib/api";
import { getWsBaseUrl } from "@/lib/useRealtime";

/**
 * Full-mesh WebRTC call over the `/ws/room/{id}` signaling relay.
 *
 * Every peer connection is created with three fixed transceivers, in this order:
 *   0 = microphone audio, 1 = camera video, 2 = screen-share video.
 * The newcomer to a room sends the (only) offer to each existing peer; existing
 * peers only answer. Toggling mic/camera/screen swaps tracks with
 * `sender.replaceTrack()`, so no renegotiation (and no offer glare) ever happens
 * after the initial handshake. On/off state travels as `room.media_state`.
 */

export type MediaSlot = "audio" | "camera" | "screen";
const SLOTS: MediaSlot[] = ["audio", "camera", "screen"];

export interface PeerMediaState {
  mic: boolean;
  cam: boolean;
  screen: boolean;
  hand: boolean;
}

export interface RemotePeer {
  id: string;
  streams: Partial<Record<MediaSlot, MediaStream>>;
  state: PeerMediaState;
  connection: RTCPeerConnectionState | "new";
  /** Set by providers that detect remote voice activity (LiveKit). */
  speaking?: boolean;
}

export interface FloatingReaction {
  id: string;
  peerId: string;
  emoji: string;
}

const EMPTY_STATE: PeerMediaState = { mic: false, cam: false, screen: false, hand: false };
const REACTION_TTL_MS = 4000;

function iceServers(): RTCIceServer[] {
  // Set NEXT_PUBLIC_ICE_SERVERS to a JSON array (including a TURN server) for
  // calls between different networks; STUN alone only works when NATs allow it.
  const raw = process.env.NEXT_PUBLIC_ICE_SERVERS;
  if (raw) {
    try {
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed) && parsed.length > 0) return parsed as RTCIceServer[];
    } catch {
      /* fall through to default */
    }
  }
  return [{ urls: "stun:stun.l.google.com:19302" }];
}

interface PeerEntry {
  pc: RTCPeerConnection;
  isOfferer: boolean;
  pendingIce: RTCIceCandidateInit[];
}

/** Shared shape of every call transport (mesh here, LiveKit SFU in useLiveKitCall). */
export interface CallApi {
  selfId: string | null;
  signalingConnected: boolean;
  peers: RemotePeer[];
  local: PeerMediaState;
  micStream: MediaStream | null;
  camStream: MediaStream | null;
  screenStream: MediaStream | null;
  reactions: FloatingReaction[];
  notice: string | null;
  setNotice: (n: string | null) => void;
  toggleMic: () => Promise<void>;
  toggleCam: () => Promise<void>;
  toggleScreen: () => Promise<void>;
  toggleHand: () => void;
  sendReaction: (emoji: string) => void;
}

export function useMeshCall(
  roomId: string,
  actorOverride: string | null,
  enabled = true,
  serverIceServers: RTCIceServer[] | null = null
): CallApi {
  const [peers, setPeers] = useState<Record<string, RemotePeer>>({});
  const [local, setLocal] = useState<PeerMediaState>(EMPTY_STATE);
  const [micStream, setMicStream] = useState<MediaStream | null>(null);
  const [camStream, setCamStream] = useState<MediaStream | null>(null);
  const [screenStream, setScreenStream] = useState<MediaStream | null>(null);
  const [reactions, setReactions] = useState<FloatingReaction[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [selfId, setSelfId] = useState<string | null>(null);
  const [signalingConnected, setSignalingConnected] = useState(false);

  const wsRef = useRef<WebSocket | null>(null);
  // STUN/TURN from the backend (short-lived TURN credentials) beat the env/default list.
  const iceRef = useRef<RTCIceServer[] | null>(serverIceServers);
  iceRef.current = serverIceServers;
  const peersRef = useRef<Map<string, PeerEntry>>(new Map());
  const tracksRef = useRef<Record<MediaSlot, MediaStreamTrack | null>>({
    audio: null,
    camera: null,
    screen: null,
  });
  const localStateRef = useRef<PeerMediaState>(EMPTY_STATE);

  const send = useCallback((msg: Record<string, unknown>) => {
    const ws = wsRef.current;
    if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
  }, []);

  const patchPeer = useCallback((peerId: string, patch: (p: RemotePeer) => RemotePeer) => {
    setPeers((prev) => {
      const base: RemotePeer = prev[peerId] ?? {
        id: peerId,
        streams: {},
        state: EMPTY_STATE,
        connection: "new",
      };
      return { ...prev, [peerId]: patch(base) };
    });
  }, []);

  const removePeer = useCallback((peerId: string) => {
    peersRef.current.get(peerId)?.pc.close();
    peersRef.current.delete(peerId);
    setPeers((prev) => {
      const copy = { ...prev };
      delete copy[peerId];
      return copy;
    });
  }, []);

  /** Point each transceiver's sender at the current local track (or nothing). */
  const applyLocalTracks = useCallback(async (pc: RTCPeerConnection) => {
    const transceivers = pc.getTransceivers();
    await Promise.all(
      SLOTS.map(async (slot, idx) => {
        const t = transceivers[idx];
        if (!t) return;
        // Must be sendrecv before the answer is created, even with no local track yet:
        // an answerer that answers "recvonly" can never send later without renegotiating.
        if (t.direction !== "sendrecv") t.direction = "sendrecv";
        if (t.sender.track === tracksRef.current[slot]) return;
        try {
          await t.sender.replaceTrack(tracksRef.current[slot]);
        } catch {
          /* connection closing */
        }
      })
    );
  }, []);

  const broadcastState = useCallback(() => {
    send({ type: "room.media_state", payload: localStateRef.current });
  }, [send]);

  const createPeer = useCallback(
    (peerId: string, isOfferer: boolean): PeerEntry => {
      const existing = peersRef.current.get(peerId);
      if (existing) return existing;

      const pc = new RTCPeerConnection({
        iceServers: iceRef.current && iceRef.current.length > 0 ? iceRef.current : iceServers(),
      });
      const entry: PeerEntry = { pc, isOfferer, pendingIce: [] };
      peersRef.current.set(peerId, entry);

      if (isOfferer) {
        pc.addTransceiver("audio", { direction: "sendrecv" });
        pc.addTransceiver("video", { direction: "sendrecv" });
        pc.addTransceiver("video", { direction: "sendrecv" });
      }

      pc.onicecandidate = (ev) => {
        if (ev.candidate) {
          send({ type: "webrtc.ice", target_peer_id: peerId, payload: ev.candidate.toJSON() });
        }
      };

      pc.ontrack = (ev) => {
        const idx = pc.getTransceivers().indexOf(ev.transceiver);
        const slot = SLOTS[idx];
        if (!slot) return;
        const stream = new MediaStream([ev.track]);
        patchPeer(peerId, (p) => ({ ...p, streams: { ...p.streams, [slot]: stream } }));
      };

      pc.onconnectionstatechange = () => {
        patchPeer(peerId, (p) => ({ ...p, connection: pc.connectionState }));
        // Only the original offerer restarts ICE, so both sides never offer at once.
        if (pc.connectionState === "failed" && entry.isOfferer) {
          void (async () => {
            try {
              const offer = await pc.createOffer({ iceRestart: true });
              await pc.setLocalDescription(offer);
              send({ type: "webrtc.offer", target_peer_id: peerId, payload: pc.localDescription });
            } catch {
              /* peer gone */
            }
          })();
        }
      };

      patchPeer(peerId, (p) => p);
      return entry;
    },
    [patchPeer, send]
  );

  const flushIce = async (entry: PeerEntry) => {
    const queued = entry.pendingIce.splice(0);
    for (const c of queued) {
      try {
        await entry.pc.addIceCandidate(c);
      } catch {
        /* stale candidate */
      }
    }
  };

  const pushReaction = useCallback((peerId: string, emoji: string) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    setReactions((prev) => [...prev.slice(-20), { id, peerId, emoji }]);
    setTimeout(() => setReactions((prev) => prev.filter((r) => r.id !== id)), REACTION_TTL_MS);
  }, []);

  // Signaling connection lifecycle.
  useEffect(() => {
    if (!enabled || typeof window === "undefined" || typeof RTCPeerConnection === "undefined") return;
    let closed = false;
    let ping: ReturnType<typeof setInterval> | null = null;
    const peerMap = peersRef.current;

    void (async () => {
      let ws: WebSocket;
      try {
        const { ticket } = await api.createWsTicket(actorOverride, `room:${roomId}`);
        if (closed) return;
        ws = new WebSocket(`${getWsBaseUrl()}/ws/room/${roomId}?${new URLSearchParams({ ticket })}`);
      } catch {
        setNotice("Couldn't connect to the call. Check your connection and rejoin.");
        return;
      }
      wsRef.current = ws;
      ws.onopen = () => setSignalingConnected(true);
      ws.onclose = () => setSignalingConnected(false);
      ping = setInterval(() => {
        if (ws.readyState === WebSocket.OPEN) ws.send("ping");
      }, 25000);

      ws.onmessage = async (event) => {
        if (closed || event.data === "pong") return;
        let msg: {
          type: string;
          peer_id?: string;
          peers?: string[];
          from_peer_id?: string;
          payload?: unknown;
        };
        try {
          msg = JSON.parse(event.data);
        } catch {
          return;
        }
        const from = msg.from_peer_id;
        try {
          switch (msg.type) {
            case "room.peers": {
              if (msg.peer_id) setSelfId(msg.peer_id);
              for (const remoteId of msg.peers ?? []) {
                const entry = createPeer(remoteId, true);
                await applyLocalTracks(entry.pc);
                const offer = await entry.pc.createOffer();
                await entry.pc.setLocalDescription(offer);
                send({ type: "webrtc.offer", target_peer_id: remoteId, payload: entry.pc.localDescription });
              }
              broadcastState();
              break;
            }
            case "peer.joined":
              if (msg.peer_id) {
                createPeer(msg.peer_id, false);
                broadcastState();
              }
              break;
            case "peer.left":
              if (msg.peer_id) removePeer(msg.peer_id);
              break;
            case "webrtc.offer": {
              if (!from || !msg.payload) break;
              const entry = createPeer(from, false);
              await entry.pc.setRemoteDescription(msg.payload as RTCSessionDescriptionInit);
              await flushIce(entry);
              await applyLocalTracks(entry.pc);
              const answer = await entry.pc.createAnswer();
              await entry.pc.setLocalDescription(answer);
              send({ type: "webrtc.answer", target_peer_id: from, payload: entry.pc.localDescription });
              break;
            }
            case "webrtc.answer": {
              const entry = from ? peerMap.get(from) : undefined;
              if (!entry || !msg.payload || entry.pc.signalingState !== "have-local-offer") break;
              await entry.pc.setRemoteDescription(msg.payload as RTCSessionDescriptionInit);
              await flushIce(entry);
              break;
            }
            case "webrtc.ice": {
              const entry = from ? peerMap.get(from) : undefined;
              if (!entry || !msg.payload) break;
              const cand = msg.payload as RTCIceCandidateInit;
              if (entry.pc.remoteDescription) {
                await entry.pc.addIceCandidate(cand);
              } else {
                entry.pendingIce.push(cand);
              }
              break;
            }
            case "room.media_state":
              if (from && msg.payload) {
                const st = msg.payload as PeerMediaState;
                patchPeer(from, (p) => ({ ...p, state: { ...EMPTY_STATE, ...st } }));
              }
              break;
            case "room.reaction": {
              const emoji = (msg.payload as { emoji?: string } | undefined)?.emoji;
              if (from && emoji) pushReaction(from, emoji);
              break;
            }
          }
        } catch (err) {
          console.warn("[call] signaling step failed", msg.type, err);
        }
      };
    })();

    return () => {
      closed = true;
      if (ping) clearInterval(ping);
      wsRef.current?.close();
      wsRef.current = null;
      for (const entry of peerMap.values()) entry.pc.close();
      peerMap.clear();
      setPeers({});
      setSignalingConnected(false);
    };
  }, [enabled, roomId, actorOverride, createPeer, applyLocalTracks, removePeer, broadcastState, patchPeer, pushReaction, send]);

  // Release devices when leaving the call.
  useEffect(() => {
    const tracks = tracksRef.current;
    return () => {
      for (const slot of SLOTS) tracks[slot]?.stop();
    };
  }, []);

  const setLocalState = useCallback(
    (patch: Partial<PeerMediaState>) => {
      localStateRef.current = { ...localStateRef.current, ...patch };
      setLocal(localStateRef.current);
      broadcastState();
    },
    [broadcastState]
  );

  const setTrack = useCallback(
    async (slot: MediaSlot, track: MediaStreamTrack | null) => {
      const prev = tracksRef.current[slot];
      if (prev && prev !== track) prev.stop();
      tracksRef.current[slot] = track;
      await Promise.all([...peersRef.current.values()].map((e) => applyLocalTracks(e.pc)));
    },
    [applyLocalTracks]
  );

  const toggleMic = useCallback(async () => {
    setNotice(null);
    if (localStateRef.current.mic) {
      await setTrack("audio", null);
      setMicStream(null);
      setLocalState({ mic: false });
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      await setTrack("audio", stream.getAudioTracks()[0] ?? null);
      setMicStream(stream);
      setLocalState({ mic: true });
    } catch {
      setNotice(mediaErrorHint("Microphone"));
    }
  }, [setLocalState, setTrack]);

  const toggleCam = useCallback(async () => {
    setNotice(null);
    if (localStateRef.current.cam) {
      await setTrack("camera", null);
      setCamStream(null);
      setLocalState({ cam: false });
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 1280 }, height: { ideal: 720 } },
      });
      await setTrack("camera", stream.getVideoTracks()[0] ?? null);
      setCamStream(stream);
      setLocalState({ cam: true });
    } catch {
      setNotice(mediaErrorHint("Camera"));
    }
  }, [setLocalState, setTrack]);

  const stopScreen = useCallback(async () => {
    await setTrack("screen", null);
    setScreenStream(null);
    setLocalState({ screen: false });
  }, [setLocalState, setTrack]);

  const toggleScreen = useCallback(async () => {
    setNotice(null);
    if (localStateRef.current.screen) {
      await stopScreen();
      return;
    }
    if (!navigator.mediaDevices?.getDisplayMedia) {
      setNotice("Screen sharing isn't supported in this browser.");
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getDisplayMedia({ video: true });
      const track = stream.getVideoTracks()[0] ?? null;
      if (track) track.onended = () => void stopScreen();
      await setTrack("screen", track);
      setScreenStream(stream);
      setLocalState({ screen: true });
    } catch {
      /* user cancelled the picker */
    }
  }, [setLocalState, setTrack, stopScreen]);

  const toggleHand = useCallback(() => {
    setLocalState({ hand: !localStateRef.current.hand });
  }, [setLocalState]);

  const sendReaction = useCallback(
    (emoji: string) => {
      send({ type: "room.reaction", payload: { emoji } });
      pushReaction(selfId ?? "self", emoji);
    },
    [pushReaction, selfId, send]
  );

  return {
    selfId,
    signalingConnected,
    peers: Object.values(peers),
    local,
    micStream,
    camStream,
    screenStream,
    reactions,
    notice,
    setNotice,
    toggleMic,
    toggleCam,
    toggleScreen,
    toggleHand,
    sendReaction,
  };
}

export function mediaErrorHint(device: string): string {
  if (typeof window !== "undefined" && !window.isSecureContext) {
    return `${device} needs HTTPS or localhost. Open the app via https:// or http://localhost.`;
  }
  return `${device} permission was declined or no device was found.`;
}
