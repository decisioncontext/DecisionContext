"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ConnectionState,
  DisconnectReason,
  Room,
  RoomEvent,
  Track,
  VideoPresets,
  type Participant as LkParticipant,
} from "livekit-client";
import {
  mediaErrorHint,
  type CallApi,
  type FloatingReaction,
  type MediaSlot,
  type PeerMediaState,
  type RemotePeer,
} from "@/lib/useMeshCall";

/**
 * Call transport through a LiveKit SFU: each client uploads its media once and
 * the server forwards it, so calls scale past the mesh's ~6 people and get
 * LiveKit's TURN relay and reconnection handling.
 *
 * Exposes the same CallApi as useMeshCall so the call UI is transport-agnostic.
 * Raise-hand rides on participant attributes; reactions on the "reaction" data topic.
 */

const SOURCES: [MediaSlot, Track.Source][] = [
  ["audio", Track.Source.Microphone],
  ["camera", Track.Source.Camera],
  ["screen", Track.Source.ScreenShare],
];
const EMPTY_STATE: PeerMediaState = { mic: false, cam: false, screen: false, hand: false };
const REACTION_TTL_MS = 4000;
const REACTION_TOPIC = "reaction";

export function useLiveKitCall(conn: { url: string; token: string } | null): CallApi {
  const [peers, setPeers] = useState<RemotePeer[]>([]);
  const [local, setLocal] = useState<PeerMediaState>(EMPTY_STATE);
  const [micStream, setMicStream] = useState<MediaStream | null>(null);
  const [camStream, setCamStream] = useState<MediaStream | null>(null);
  const [screenStream, setScreenStream] = useState<MediaStream | null>(null);
  const [reactions, setReactions] = useState<FloatingReaction[]>([]);
  const [notice, setNotice] = useState<string | null>(null);
  const [selfId, setSelfId] = useState<string | null>(null);
  const [connected, setConnected] = useState(false);

  const roomRef = useRef<Room | null>(null);
  // One MediaStream per track, reused across syncs so <video>/<audio> elements
  // aren't handed a new srcObject (and restarted) on every room event.
  const streamCache = useRef<Map<MediaStreamTrack, MediaStream>>(new Map());

  const streamFor = useCallback((track: MediaStreamTrack | undefined): MediaStream | undefined => {
    if (!track) return undefined;
    let s = streamCache.current.get(track);
    if (!s) {
      s = new MediaStream([track]);
      streamCache.current.set(track, s);
    }
    return s;
  }, []);

  const pushReaction = useCallback((peerId: string, emoji: string) => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    setReactions((prev) => [...prev.slice(-20), { id, peerId, emoji }]);
    setTimeout(() => setReactions((prev) => prev.filter((r) => r.id !== id)), REACTION_TTL_MS);
  }, []);

  /** Rebuild React state from the LiveKit room (cheap; called on every room event). */
  const sync = useCallback(() => {
    const room = roomRef.current;
    if (!room) return;
    const stateOf = (p: LkParticipant): PeerMediaState => {
      const live = (src: Track.Source) => {
        const pub = p.getTrackPublication(src);
        return Boolean(pub && !pub.isMuted && pub.track);
      };
      return {
        mic: live(Track.Source.Microphone),
        cam: live(Track.Source.Camera),
        screen: live(Track.Source.ScreenShare),
        hand: p.attributes?.hand === "1",
      };
    };

    setPeers(
      [...room.remoteParticipants.values()].map((p) => {
        const streams: RemotePeer["streams"] = {};
        for (const [slot, src] of SOURCES) {
          const s = streamFor(p.getTrackPublication(src)?.track?.mediaStreamTrack);
          if (s) streams[slot] = s;
        }
        return {
          id: p.identity,
          streams,
          state: stateOf(p),
          connection: "connected",
          speaking: p.isSpeaking,
        };
      })
    );

    const lp = room.localParticipant;
    setLocal(stateOf(lp));
    const localTrack = (src: Track.Source) =>
      streamFor(lp.getTrackPublication(src)?.track?.mediaStreamTrack) ?? null;
    setMicStream(localTrack(Track.Source.Microphone));
    setCamStream(localTrack(Track.Source.Camera));
    setScreenStream(localTrack(Track.Source.ScreenShare));
  }, [streamFor]);

  useEffect(() => {
    if (!conn) return;
    const room = new Room({
      adaptiveStream: false, // we render raw MediaStreams, not LiveKit-attached elements
      dynacast: true,
      audioCaptureDefaults: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      videoCaptureDefaults: { resolution: VideoPresets.h720.resolution },
    });
    roomRef.current = room;
    const cache = streamCache.current;

    const syncEvents = [
      RoomEvent.ParticipantConnected,
      RoomEvent.ParticipantDisconnected,
      RoomEvent.TrackSubscribed,
      RoomEvent.TrackUnsubscribed,
      RoomEvent.TrackMuted,
      RoomEvent.TrackUnmuted,
      RoomEvent.TrackPublished,
      RoomEvent.TrackUnpublished,
      RoomEvent.LocalTrackPublished,
      RoomEvent.LocalTrackUnpublished,
      RoomEvent.ActiveSpeakersChanged,
      RoomEvent.ParticipantAttributesChanged,
    ] as const;
    for (const ev of syncEvents) room.on(ev, sync);

    room.on(RoomEvent.ConnectionStateChanged, (state: ConnectionState) => {
      setConnected(state === ConnectionState.Connected);
      if (state === ConnectionState.Reconnecting) setNotice("Connection lost. Reconnecting…");
      if (state === ConnectionState.Connected) setNotice(null);
    });
    room.on(RoomEvent.Disconnected, (reason?: DisconnectReason) => {
      setConnected(false);
      if (reason === DisconnectReason.DUPLICATE_IDENTITY) {
        setNotice("You joined this call from another tab or device, so this one was disconnected.");
      } else if (reason === DisconnectReason.ROOM_DELETED) {
        setNotice("This call has ended.");
      } else if (reason !== DisconnectReason.CLIENT_INITIATED) {
        setNotice("Disconnected from the call. Rejoin to continue.");
      }
    });
    room.on(RoomEvent.DataReceived, (payload, participant, _kind, topic) => {
      if (topic !== REACTION_TOPIC || !participant) return;
      try {
        const { emoji } = JSON.parse(new TextDecoder().decode(payload)) as { emoji?: string };
        if (typeof emoji === "string" && emoji.length <= 16) pushReaction(participant.identity, emoji);
      } catch {
        /* ignore malformed data */
      }
    });

    room
      .connect(conn.url, conn.token)
      .then(() => {
        setSelfId(room.localParticipant.identity);
        sync();
      })
      .catch((err: unknown) => {
        setNotice(
          `Couldn't reach the media server (${err instanceof Error ? err.message : "unknown error"}).`
        );
      });

    return () => {
      room.removeAllListeners();
      void room.disconnect();
      roomRef.current = null;
      cache.clear();
      setPeers([]);
      setLocal(EMPTY_STATE);
      setMicStream(null);
      setCamStream(null);
      setScreenStream(null);
      setConnected(false);
    };
  }, [conn?.url, conn?.token, sync, pushReaction]); // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = useCallback(
    async (slot: MediaSlot, device: string) => {
      const room = roomRef.current;
      if (!room) return;
      setNotice(null);
      const lp = room.localParticipant;
      try {
        if (slot === "audio") await lp.setMicrophoneEnabled(!lp.isMicrophoneEnabled);
        else if (slot === "camera") await lp.setCameraEnabled(!lp.isCameraEnabled);
        else await lp.setScreenShareEnabled(!lp.isScreenShareEnabled);
      } catch (err) {
        // Cancelling the screen picker is not an error worth showing.
        if (!(slot === "screen" && err instanceof DOMException && err.name === "NotAllowedError")) {
          setNotice(mediaErrorHint(device));
        }
      }
      sync();
    },
    [sync]
  );

  const toggleHand = useCallback(() => {
    const room = roomRef.current;
    if (!room) return;
    const next = room.localParticipant.attributes?.hand === "1" ? "0" : "1";
    void room.localParticipant.setAttributes({ hand: next }).then(sync);
  }, [sync]);

  const sendReaction = useCallback(
    (emoji: string) => {
      const room = roomRef.current;
      if (!room) return;
      void room.localParticipant.publishData(new TextEncoder().encode(JSON.stringify({ emoji })), {
        reliable: true,
        topic: REACTION_TOPIC,
      });
      pushReaction(room.localParticipant.identity, emoji);
    },
    [pushReaction]
  );

  return {
    selfId,
    signalingConnected: connected,
    peers,
    local,
    micStream,
    camStream,
    screenStream,
    reactions,
    notice,
    setNotice,
    toggleMic: () => toggle("audio", "Microphone"),
    toggleCam: () => toggle("camera", "Camera"),
    toggleScreen: () => toggle("screen", "Screen share"),
    toggleHand,
    sendReaction,
  };
}
