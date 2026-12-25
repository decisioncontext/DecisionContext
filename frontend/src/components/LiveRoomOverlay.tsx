"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  Bot,
  Check,
  Hand,
  SmilePlus,
  CheckSquare,
  Link2,
  Maximize2,
  Mic,
  MicOff,
  Minimize2,
  Monitor,
  MonitorOff,
  PhoneOff,
  Plus,
  Radio,
  Send,
  Sparkles,
  Square,
  UserPlus,
  Video,
  VideoOff,
} from "lucide-react";
import { cn } from "@/lib/utils";
import { type FloatingReaction, type RemotePeer } from "@/lib/useMeshCall";
import { useRoomCall } from "@/lib/useRoomCall";
import { playJoinSound, playLeaveSound } from "@/lib/sounds";
import { EmojiPicker, QUICK_REACTIONS } from "@/components/ui/emoji-picker";
import type { LiveRoomSession, Participant } from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ParticipantAvatar } from "@/components/ui/avatar";

interface SpeechRecognitionInstance {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: SpeechRecognitionResultEvent) => void) | null;
  onerror: ((event: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

interface SpeechRecognitionResultEvent {
  resultIndex: number;
  results: {
    length: number;
    [idx: number]: {
      isFinal: boolean;
      [altIdx: number]: { transcript: string };
    };
  };
}

function StreamVideo({
  stream,
  muted = true,
  mirror = false,
  className,
}: {
  stream: MediaStream;
  muted?: boolean;
  mirror?: boolean;
  className?: string;
}) {
  const ref = useRef<HTMLVideoElement>(null);
  useEffect(() => {
    if (ref.current && ref.current.srcObject !== stream) ref.current.srcObject = stream;
  }, [stream]);
  return (
    <video
      ref={ref}
      autoPlay
      playsInline
      muted={muted}
      className={cn(className, mirror && "-scale-x-100")}
    />
  );
}

/** Always mounted (even when the overlay is collapsed) so remote audio keeps playing. */
function RemoteAudio({ stream, onBlocked }: { stream: MediaStream; onBlocked: () => void }) {
  const ref = useRef<HTMLAudioElement>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.srcObject = stream;
    el.play().catch((err: unknown) => {
      // AbortError just means a newer srcObject/play() superseded this one.
      if (err instanceof DOMException && err.name === "NotAllowedError") onBlocked();
    });
  }, [stream, onBlocked]);
  return <audio ref={ref} autoPlay className="hidden" data-remote-audio />;
}

/** Native browser full screen for one element (shared screen, a video tile). */
function useFullscreen<T extends HTMLElement>() {
  const ref = useRef<T>(null);
  const [isFull, setIsFull] = useState(false);
  useEffect(() => {
    const onChange = () => setIsFull(Boolean(ref.current && document.fullscreenElement === ref.current));
    document.addEventListener("fullscreenchange", onChange);
    document.addEventListener("webkitfullscreenchange", onChange);
    return () => {
      document.removeEventListener("fullscreenchange", onChange);
      document.removeEventListener("webkitfullscreenchange", onChange);
    };
  }, []);
  const toggle = useCallback(() => {
    const el = ref.current as (T & { webkitRequestFullscreen?: () => void }) | null;
    if (!el) return;
    if (document.fullscreenElement) {
      void document.exitFullscreen().catch(() => {});
    } else if (el.requestFullscreen) {
      void el.requestFullscreen().catch(() => {});
    } else {
      el.webkitRequestFullscreen?.(); // Safari
    }
  }, []);
  return { ref, isFull, toggle };
}

function FullscreenButton({
  isFull,
  onClick,
  label,
  className,
}: {
  isFull: boolean;
  onClick: () => void;
  label: string;
  className?: string;
}) {
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      className={cn(
        "inline-flex items-center gap-1 rounded-md bg-black/60 px-1.5 py-1 text-[10.5px] font-medium text-white hover:bg-black/80",
        className
      )}
      title={isFull ? "Exit full screen (Esc)" : label}
      aria-label={isFull ? "Exit full screen" : label}
    >
      {isFull ? <Minimize2 className="h-3.5 w-3.5" /> : <Maximize2 className="h-3.5 w-3.5" />}
      <span>{isFull ? "Exit full screen" : "Full screen"}</span>
    </button>
  );
}

function CallTile({
  name,
  participant,
  stream,
  camOn,
  micOn,
  hand,
  isLocal,
  level = 0,
  connecting,
  failed,
}: {
  name: string;
  participant?: Participant;
  stream?: MediaStream | null;
  camOn: boolean;
  micOn: boolean;
  hand: boolean;
  isLocal?: boolean;
  level?: number;
  connecting?: boolean;
  failed?: boolean;
}) {
  const speaking = micOn && level > 18;
  const fs = useFullscreen<HTMLDivElement>();
  const showVideo = camOn && Boolean(stream);
  return (
    <div
      ref={fs.ref}
      onDoubleClick={showVideo ? fs.toggle : undefined}
      className={cn(
        "group relative overflow-hidden bg-zinc-900 transition-shadow",
        fs.isFull ? "h-full w-full" : "aspect-video rounded-xl border",
        speaking ? "border-emerald-400 shadow-[0_0_0_2px_rgba(52,211,153,0.5)]" : "border-white/[0.08]"
      )}
    >
      {showVideo && stream ? (
        <StreamVideo
          stream={stream}
          mirror={isLocal}
          className={cn("h-full w-full", fs.isFull ? "object-contain" : "object-cover")}
        />
      ) : (
        <div className="flex h-full w-full flex-col items-center justify-center gap-2">
          <ParticipantAvatar participant={participant} size="md" />
          {failed ? (
            <span className="px-2 text-center text-[10px] text-red-300">
              Can&apos;t reach this person&apos;s audio/video
            </span>
          ) : (
            connecting && <span className="text-[10px] text-zinc-400">Connecting…</span>
          )}
        </div>
      )}
      <div className="absolute bottom-1.5 left-1.5 flex items-center gap-1 rounded-md bg-black/55 px-1.5 py-0.5 text-[10.5px] font-medium text-white">
        {micOn ? <Mic className="h-3 w-3 text-emerald-300" /> : <MicOff className="h-3 w-3 text-red-300" />}
        <span className="max-w-[9rem] truncate">{isLocal ? `${name} (You)` : name}</span>
      </div>
      {hand && (
        <span className="absolute right-1.5 top-1.5 animate-bounce text-lg" title="Hand raised">
          ✋
        </span>
      )}
      {showVideo && (
        <FullscreenButton
          isFull={fs.isFull}
          onClick={fs.toggle}
          label={`View ${isLocal ? "your" : `${name}'s`} video full screen`}
          className={cn(
            "absolute bottom-1.5 right-1.5 transition-opacity",
            fs.isFull ? "opacity-100" : "opacity-0 group-hover:opacity-100 focus:opacity-100"
          )}
        />
      )}
    </div>
  );
}

function ReactionLayer({
  reactions,
  nameOf,
}: {
  reactions: FloatingReaction[];
  nameOf: (peerId: string) => string;
}) {
  return (
    <div className="pointer-events-none absolute inset-0 overflow-hidden">
      {reactions.map((r) => {
        // Stable pseudo-random horizontal lane per reaction.
        const lane = [...r.id].reduce((a, c) => a + c.charCodeAt(0), 0) % 70;
        return (
          <div
            key={r.id}
            className="absolute bottom-2 flex flex-col items-center animate-float-up"
            style={{ left: `${10 + lane}%` }}
          >
            <span className="text-3xl drop-shadow">{r.emoji}</span>
            <span className="rounded bg-black/55 px-1 text-[9px] text-white">{nameOf(r.peerId)}</span>
          </div>
        );
      })}
    </div>
  );
}

export function LiveRoomOverlay({
  room,
  nodeTitle,
  participants,
  currentActor,
  actorOverride = null,
  onSendTranscript,
  onInviteParticipant,
  onCanvasAction,
  onEndRoom,
  onSummarize,
  onOpenNode,
  onLeave,
}: {
  room: LiveRoomSession;
  nodeTitle: string;
  participants: Participant[];
  currentActor: Participant;
  actorOverride?: string | null;
  onSendTranscript: (roomId: string, text: string) => Promise<void>;
  onInviteParticipant: (roomId: string, participantId: string) => Promise<void>;
  onCanvasAction: (
    roomId: string,
    payload: {
      action: "add" | "toggle";
      note_id?: string;
      kind?: string;
      text?: string;
    }
  ) => Promise<void>;
  onEndRoom: (roomId: string) => Promise<void>;
  onSummarize: (roomId: string) => Promise<void>;
  onOpenNode: (nodeId: string) => void;
  onLeave: () => void;
}) {
  const [expanded, setExpanded] = useState(true);
  const [dictationOn, setDictationOn] = useState(false);
  const [interimCaption, setInterimCaption] = useState("");
  const [voiceLevel, setVoiceLevel] = useState(0);
  const [mediaNotice, setMediaNotice] = useState<string | null>(null);
  const [utterance, setUtterance] = useState("");
  const [summarizing, setSummarizing] = useState(false);
  const [canvasInput, setCanvasInput] = useState("");
  const [canvasKind, setCanvasKind] = useState<"decision" | "action" | "risk">("decision");
  const [sending, setSending] = useState(false);
  const [inviteOpen, setInviteOpen] = useState(false);
  const [linkCopied, setLinkCopied] = useState(false);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [audioBlocked, setAudioBlocked] = useState(false);

  const call = useRoomCall(room.id, actorOverride ?? null);
  const screenFs = useFullscreen<HTMLDivElement>();
  const micOn = call.local.mic;
  const camOn = call.local.cam;
  const screenOn = call.local.screen;
  const notice = call.notice || mediaNotice;

  const recognitionRef = useRef<SpeechRecognitionInstance | null>(null);
  const onSendTranscriptRef = useRef(onSendTranscript);
  onSendTranscriptRef.current = onSendTranscript;
  const markAudioBlocked = useCallback(() => setAudioBlocked(true), []);

  const partMap = new Map(participants.map((p) => [p.id, p]));
  const nameOf = (peerId: string) =>
    peerId === call.selfId || peerId === "self" ? "You" : partMap.get(peerId)?.name || "Guest";
  const roomParticipants = room.participant_ids
    .map((id) => partMap.get(id))
    .filter((p): p is Participant => Boolean(p));
  const invitable = participants.filter(
    (p) => p.kind === "human" && p.is_active && !room.participant_ids.includes(p.id)
  );
  const remoteSharer: RemotePeer | undefined = call.peers.find(
    (p) => p.state.screen && p.streams.screen
  );
  const stageScreen = call.screenStream ?? remoteSharer?.streams.screen ?? null;
  const stageLabel = call.screenStream ? "You are presenting" : remoteSharer ? `${nameOf(remoteSharer.id)} is presenting` : "";

  // Chime when someone joins or leaves the call.
  const peerIdsKey = call.peers.map((p) => p.id).sort().join(",");
  const prevPeersRef = useRef<string[] | null>(null);
  useEffect(() => {
    const now = peerIdsKey ? peerIdsKey.split(",") : [];
    const prev = prevPeersRef.current;
    prevPeersRef.current = now;
    if (prev === null) return; // first render: don't chime for people already here
    if (now.some((id) => !prev.includes(id))) playJoinSound();
    else if (prev.some((id) => !now.includes(id))) playLeaveSound();
  }, [peerIdsKey]);

  // Local mic level meter (drives the speaking ring on your own tile).
  useEffect(() => {
    const stream = call.micStream;
    if (!stream || typeof window === "undefined") {
      setVoiceLevel(0);
      return;
    }
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 64;
    ctx.createMediaStreamSource(stream).connect(analyser);
    const buf = new Uint8Array(analyser.frequencyBinCount);
    let raf = 0;
    const tick = () => {
      analyser.getByteFrequencyData(buf);
      const avg = buf.reduce((x, y) => x + y, 0) / Math.max(1, buf.length);
      setVoiceLevel(Math.min(100, Math.round((avg / 128) * 100)));
      raf = requestAnimationFrame(tick);
    };
    tick();
    return () => {
      cancelAnimationFrame(raf);
      ctx.close().catch(() => {});
    };
  }, [call.micStream]);

  useEffect(() => () => recognitionRef.current?.stop(), []);

  const toggleMicrophone = () => void call.toggleMic();
  const toggleCamera = () => void call.toggleCam();
  const toggleScreenShare = () => void call.toggleScreen();

  const enableAudio = () => {
    document.querySelectorAll<HTMLAudioElement>("audio[data-remote-audio]").forEach((el) => {
      el.play().catch(() => {});
    });
    setAudioBlocked(false);
  };

  const toggleDictation = () => {
    setMediaNotice(null);
    if (dictationOn) {
      recognitionRef.current?.stop();
      recognitionRef.current = null;
      setInterimCaption("");
      setDictationOn(false);
      return;
    }
    const w = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionInstance;
      webkitSpeechRecognition?: new () => SpeechRecognitionInstance;
    };
    const SpeechRec = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!SpeechRec) {
      setMediaNotice(
        "Browser SpeechRecognition unavailable — type notes or commands below."
      );
      return;
    }
    const rec = new SpeechRec();
    rec.continuous = true;
    rec.interimResults = true;
    rec.lang = "en-US";
    rec.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const transcript = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          const clean = transcript.trim();
          if (clean) {
            onSendTranscriptRef.current(room.id, clean).catch(() => {});
          }
          setInterimCaption("");
        } else {
          interim += transcript;
        }
      }
      if (interim) setInterimCaption(interim);
    };
    rec.onerror = () => {
      setDictationOn(false);
      setInterimCaption("");
    };
    rec.onend = () => {
      setDictationOn(false);
    };
    rec.start();
    recognitionRef.current = rec;
    setDictationOn(true);
  };

  const handleSendUtterance = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!utterance.trim() || sending) return;
    setSending(true);
    try {
      const text = utterance.trim();
      setUtterance("");
      await onSendTranscript(room.id, text);
    } finally {
      setSending(false);
    }
  };

  const copyRoomLink = () => {
    if (typeof window === "undefined") return;
    const url = room.work_node_id
      ? `${window.location.origin}/?node=${room.work_node_id}&room=${room.id}`
      : `${window.location.origin}/?room=${room.id}`;
    navigator.clipboard?.writeText(url).catch(() => {});
    setLinkCopied(true);
    setTimeout(() => setLinkCopied(false), 1800);
  };

  return (
    <div
      className={cn(
        "fixed right-5 z-40 rounded-xl border border-zinc-200/80 dark:border-white/[0.11] glass-panel transition-all overflow-hidden",
        // Collapsed, the call bar floats above chat/stream composers so they stay usable mid-call.
        expanded
          ? "bottom-5 w-[min(900px,calc(100vw-2.5rem))]"
          : "bottom-28 w-[min(600px,calc(100vw-2.5rem))]"
      )}
    >
      {/* Top Persistent Call Controls */}
      <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-zinc-200/70 dark:border-white/[0.08] px-4 py-3">
        <div className="flex items-center gap-2.5 min-w-0">
          <span className="flex h-2 w-2 rounded-full bg-emerald-500 animate-pulse shrink-0" />
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="text-xs font-semibold text-zinc-950 dark:text-zinc-100 truncate">
                {room.title}
              </span>
              <Badge tone="emerald" className="font-mono">
                <Radio className="h-2.5 w-2.5" /> {call.signalingConnected ? "Live" : "Connecting"} ({call.peers.length + 1})
                {call.provider === "livekit" && <span title="Routed through the media server"> · SFU</span>}
              </Badge>
            </div>
            {room.work_node_id ? (
              <button
                onClick={() =>
                  room.work_node_id && onOpenNode(room.work_node_id)
                }
                className="text-[11px] text-brand-500 dark:text-brand-400 hover:underline truncate"
              >
                {nodeTitle}
              </button>
            ) : (
              <span className="text-[11px] text-zinc-500 dark:text-zinc-400 truncate">
                {nodeTitle}
              </span>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 sm:shrink-0">
          <button
            onClick={copyRoomLink}
            className="rounded-full border border-zinc-200/80 dark:border-white/[0.09] bg-zinc-900/[0.04] dark:bg-white/[0.05] px-2.5 py-1 text-[11px] font-medium text-zinc-600 dark:text-zinc-300 hover:text-zinc-950 dark:hover:text-white inline-flex items-center gap-1 transition-colors"
            title="Copy Room Link"
          >
            {linkCopied ? (
              <>
                <Check className="h-3 w-3 text-emerald-500" />
                <span>Copied</span>
              </>
            ) : (
              <>
                <Link2 className="h-3 w-3" />
                <span className="hidden sm:inline">Copy Link</span>
              </>
            )}
          </button>

          <button
            onClick={toggleMicrophone}
            className={cn(
              "rounded-full border p-1.5 transition-colors",
              micOn
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                : "border-zinc-200/80 dark:border-white/[0.09] bg-zinc-900/[0.04] dark:bg-white/[0.05] text-zinc-600 dark:text-zinc-300"
            )}
            title={micOn ? "Mute Microphone" : "Enable Microphone"}
          >
            {micOn ? <Mic className="h-3.5 w-3.5" /> : <MicOff className="h-3.5 w-3.5" />}
          </button>

          <button
            onClick={toggleCamera}
            className={cn(
              "rounded-full border p-1.5 transition-colors",
              camOn
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-600 dark:text-emerald-300"
                : "border-zinc-200/80 dark:border-white/[0.09] bg-zinc-900/[0.04] dark:bg-white/[0.05] text-zinc-600 dark:text-zinc-300"
            )}
            title={camOn ? "Turn Camera Off" : "Turn Camera On"}
          >
            {camOn ? (
              <Video className="h-3.5 w-3.5" />
            ) : (
              <VideoOff className="h-3.5 w-3.5" />
            )}
          </button>

          <button
            onClick={toggleScreenShare}
            className={cn(
              "rounded-full border p-1.5 transition-colors",
              screenOn
                ? "border-brand-500/45 bg-brand-500/15 text-brand-400"
                : "border-zinc-200/80 dark:border-white/[0.09] bg-zinc-900/[0.04] dark:bg-white/[0.05] text-zinc-600 dark:text-zinc-300"
            )}
            title={screenOn ? "Stop Screen Share" : "Share Screen"}
          >
            {screenOn ? (
              <MonitorOff className="h-3.5 w-3.5" />
            ) : (
              <Monitor className="h-3.5 w-3.5" />
            )}
          </button>

          {expanded && (
            <Button
              size="xs"
              variant={dictationOn ? "emerald" : "secondary"}
              onClick={toggleDictation}
              title="Live Speech-to-Text Transcription"
            >
              {dictationOn ? "Transcribing..." : "Live Captions"}
            </Button>
          )}

          <Button
            size="xs"
            variant="secondary"
            onClick={() => setExpanded(!expanded)}
            title={expanded ? "Make the call small" : "Make the call big"}
          >
            {expanded ? (
              <Minimize2 className="h-3.5 w-3.5" />
            ) : (
              <Maximize2 className="h-3.5 w-3.5" />
            )}
          </Button>
          <Button
            size="xs"
            variant="secondary"
            disabled={summarizing}
            onClick={async () => {
              setSummarizing(true);
              try {
                await onSummarize(room.id);
              } finally {
                setSummarizing(false);
              }
            }}
            title="Summarize what was said since the last summary"
          >
            <Sparkles className="h-3 w-3" /> {summarizing ? "Summarizing…" : "Summary so far"}
          </Button>
          <Button size="xs" variant="secondary" onClick={onLeave} title="Leave the call (it keeps going for others)">
            Leave
          </Button>
          <Button
            size="xs"
            variant="danger"
            onClick={() => onEndRoom(room.id)}
            title="End the call for everyone and save the summary"
          >
            <PhoneOff className="h-3 w-3" /> End & Commit
          </Button>
        </div>
      </div>

      {call.peers.map((p) =>
        p.streams.audio ? (
          <RemoteAudio key={p.id} stream={p.streams.audio} onBlocked={markAudioBlocked} />
        ) : null
      )}

      {audioBlocked && (
        <button
          onClick={enableAudio}
          className="w-full border-b border-amber-500/30 bg-amber-500/10 px-4 py-1.5 text-left text-[11px] font-medium text-amber-700 dark:text-amber-300"
        >
          Your browser paused call audio. Click here to hear other participants.
        </button>
      )}

      {notice && (
        <div className="border-b border-zinc-200/70 dark:border-white/[0.07] bg-zinc-900/[0.04] dark:bg-white/[0.04] px-4 py-1.5 text-[11px] text-zinc-600 dark:text-zinc-300 flex items-center justify-between">
          <span>{notice}</span>
          <button
            onClick={() => {
              setMediaNotice(null);
              call.setNotice(null);
            }}
            className="text-zinc-400 hover:text-zinc-200 ml-3"
          >
            Dismiss
          </button>
        </div>
      )}

      {expanded && (
        <div className="grid grid-cols-1 md:grid-cols-12 gap-0 max-h-[78vh] overflow-y-auto">
          {/* Left Stage */}
          <div className="md:col-span-7 flex flex-col border-r border-zinc-200/70 dark:border-white/[0.07] p-4 space-y-3 overflow-hidden">
            <div className="relative">
              {stageScreen && (
                <div
                  ref={screenFs.ref}
                  onDoubleClick={screenFs.toggle}
                  className={cn(
                    "relative overflow-hidden bg-black",
                    screenFs.isFull
                      ? "flex h-full w-full items-center justify-center"
                      : "mb-2 rounded-xl border border-white/[0.08]"
                  )}
                  title={screenFs.isFull ? undefined : "Double-click for full screen"}
                >
                  <StreamVideo
                    stream={stageScreen}
                    className={cn(
                      "w-full object-contain",
                      screenFs.isFull ? "h-full" : "max-h-[50vh]"
                    )}
                  />
                  <span className="absolute left-2 top-2 rounded-md bg-black/60 px-1.5 py-0.5 text-[10.5px] font-medium text-white">
                    {stageLabel}
                  </span>
                  <FullscreenButton
                    isFull={screenFs.isFull}
                    onClick={screenFs.toggle}
                    label="View shared screen full screen"
                    className="absolute right-2 top-2"
                  />
                </div>
              )}

              <div
                className={cn(
                  "grid gap-2",
                  call.peers.length === 0 ? "grid-cols-1 sm:grid-cols-2" : call.peers.length < 3 ? "grid-cols-2" : "grid-cols-2 sm:grid-cols-3"
                )}
              >
                <CallTile
                  name={currentActor.name}
                  participant={currentActor}
                  stream={call.camStream}
                  camOn={camOn}
                  micOn={micOn}
                  hand={call.local.hand}
                  level={voiceLevel}
                  isLocal
                />
                {call.peers.map((p) => (
                  <CallTile
                    key={p.id}
                    name={nameOf(p.id)}
                    participant={partMap.get(p.id)}
                    stream={p.streams.camera}
                    camOn={p.state.cam}
                    micOn={p.state.mic}
                    hand={p.state.hand}
                    connecting={p.connection !== "connected"}
                    failed={p.connection === "failed"}
                    level={p.speaking ? 100 : 0}
                  />
                ))}
                {call.peers.length === 0 && (
                  <div className="flex aspect-video items-center justify-center rounded-xl border border-dashed border-zinc-300/70 dark:border-white/[0.1] p-3 text-center text-[11px] text-zinc-500">
                    Waiting for others to join. Use Copy Link or Invite.
                  </div>
                )}
              </div>
              <ReactionLayer reactions={call.reactions} nameOf={nameOf} />
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="relative flex flex-wrap items-center gap-1">
                {QUICK_REACTIONS.slice(0, 6).map((em) => (
                  <button
                    key={em}
                    onClick={() => call.sendReaction(em)}
                    className="rounded-full px-1.5 py-0.5 text-lg transition-transform hover:scale-125 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06]"
                    title={`React ${em}`}
                  >
                    {em}
                  </button>
                ))}
                <button
                  onClick={() => setPickerOpen((v) => !v)}
                  className="rounded-full p-1.5 text-zinc-500 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06]"
                  title="More reactions"
                >
                  <SmilePlus className="h-4 w-4" />
                </button>
                <Button
                  size="xs"
                  variant={call.local.hand ? "emerald" : "secondary"}
                  onClick={call.toggleHand}
                  title={call.local.hand ? "Lower hand" : "Raise hand"}
                >
                  <Hand className="h-3 w-3" /> {call.local.hand ? "Lower" : "Raise"}
                </Button>
                {pickerOpen && (
                  <EmojiPicker
                    className="absolute bottom-full left-0 mb-2"
                    onSelect={(em) => {
                      call.sendReaction(em);
                      setPickerOpen(false);
                    }}
                    onClose={() => setPickerOpen(false)}
                  />
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {roomParticipants
                  .filter((p) => p.kind === "agent")
                  .map((p) => (
                    <span
                      key={p.id}
                      className="flex items-center gap-1.5 rounded-full border border-brand-500/30 bg-brand-500/[0.08] px-2.5 py-1 text-[11px] text-zinc-900 dark:text-zinc-100"
                    >
                      <ParticipantAvatar participant={p} size="xs" />
                      Room Agent
                    </span>
                  ))}
              {invitable.length > 0 && (
                <div className="relative">
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() => setInviteOpen(!inviteOpen)}
                  >
                    <UserPlus className="h-3 w-3" /> Invite
                  </Button>
                  {inviteOpen && (
                    <div className="absolute right-0 mt-1 w-48 rounded-lg border border-zinc-200/80 dark:border-white/[0.1] bg-surface-1 p-1 shadow-2xl z-20">
                      {invitable.map((p) => (
                        <button
                          key={p.id}
                          onClick={async () => {
                            await onInviteParticipant(room.id, p.id);
                            setInviteOpen(false);
                          }}
                          className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs text-zinc-700 dark:text-zinc-200 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05]"
                        >
                          <ParticipantAvatar participant={p} size="xs" />
                          <span className="truncate">{p.name}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
              </div>
            </div>

            {/* Live Transcript Feed */}
            <div className="flex-1 overflow-y-auto rounded-lg border border-zinc-200/70 dark:border-white/[0.06] bg-zinc-50/50 dark:bg-surface-0/60 p-3 space-y-2 min-h-[120px] max-h-[200px]">
              {room.transcript_segments.map((seg) => {
                const isAgent = seg.speaker_id?.startsWith("agent-") || Boolean(seg.kind);
                return (
                  <div
                    key={seg.id}
                    className={cn(
                      "rounded-lg px-3 py-2 text-xs",
                      isAgent
                        ? "bg-brand-500/[0.08] border border-brand-500/20 text-zinc-900 dark:text-zinc-100"
                        : "bg-transparent hover:bg-zinc-900/[0.025] dark:hover:bg-white/[0.025] text-zinc-800 dark:text-zinc-200"
                    )}
                  >
                    <div className="flex items-center gap-1.5 text-[10px] font-semibold text-zinc-500 mb-0.5">
                      {isAgent && <Bot className="h-3 w-3 text-brand-400" />}
                      <span>{seg.speaker_name}</span>
                    </div>
                    <p className="leading-relaxed whitespace-pre-wrap">{seg.text}</p>
                  </div>
                );
              })}
              {interimCaption && (
                <div className="rounded-lg border border-dashed border-emerald-500/40 px-3 py-1.5 text-xs italic text-zinc-500">
                  {currentActor.name}: {interimCaption}...
                </div>
              )}
            </div>

            {/* Live Transcript Input */}
            <form
              onSubmit={handleSendUtterance}
              className="flex items-center gap-2 rounded-lg border border-zinc-200/90 dark:border-white/[0.09] bg-surface-1 px-3 py-1.5 focus-within:border-brand-500/60"
            >
              <span className="text-[10.5px] font-mono text-brand-400 shrink-0">
                @{currentActor.handle}
              </span>
              <input
                value={utterance}
                onChange={(e) => setUtterance(e.target.value)}
                placeholder="Post live note, @room question, or Decision: ..."
                className="flex-1 bg-transparent text-xs text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-hidden"
              />
              <Button type="submit" size="xs" variant="primary" disabled={sending}>
                <Send className="h-3 w-3" /> Send
              </Button>
            </form>
          </div>

          {/* Right Shared Co-Execution Canvas */}
          <div className="md:col-span-5 flex flex-col p-4 space-y-3 bg-zinc-50/30 dark:bg-white/[0.015] overflow-hidden">
            <div className="flex items-center justify-between">
              <span className="flex items-center gap-1.5 text-xs font-semibold text-zinc-950 dark:text-zinc-100">
                <Bot className="h-3.5 w-3.5 text-brand-400" />
                Shared Canvas
              </span>
              <span className="text-[10.5px] text-zinc-500">
                Saved to the project
              </span>
            </div>

            <div className="flex-1 overflow-y-auto space-y-2 max-h-[270px]">
              {room.canvas_notes.length === 0 ? (
                <div className="rounded-lg border border-dashed border-zinc-300/70 dark:border-white/[0.1] p-5 text-center text-[11px] text-zinc-500">
                  Decisions and action items captured during the call appear here, and AI suggests the updates they lead to.
                </div>
              ) : (
                room.canvas_notes.map((note) => (
                  <button
                    key={note.id}
                    onClick={() =>
                      onCanvasAction(room.id, {
                        action: "toggle",
                        note_id: note.id,
                      })
                    }
                    className="flex w-full items-start gap-2 rounded-lg border border-zinc-200/80 dark:border-white/[0.07] bg-surface-1/80 p-2.5 text-left text-xs hover:border-brand-500/40 transition-colors"
                  >
                    {note.resolved ? (
                      <CheckSquare className="h-3.5 w-3.5 text-emerald-500 shrink-0 mt-0.5" />
                    ) : (
                      <Square className="h-3.5 w-3.5 text-zinc-400 shrink-0 mt-0.5" />
                    )}
                    <div className="min-w-0 flex-1">
                      <span className="mr-1.5 rounded-md bg-brand-500/12 px-1.5 py-0.5 text-[11px] font-medium text-brand-500 dark:text-brand-300">
                        {note.kind}
                      </span>
                      <span
                        className={cn(
                          note.resolved
                            ? "line-through text-zinc-400"
                            : "text-zinc-800 dark:text-zinc-200"
                        )}
                      >
                        {note.text}
                      </span>
                    </div>
                  </button>
                ))
              )}
            </div>

            <form
              onSubmit={async (e) => {
                e.preventDefault();
                if (!canvasInput.trim()) return;
                await onCanvasAction(room.id, {
                  action: "add",
                  kind: canvasKind,
                  text: canvasInput.trim(),
                });
                setCanvasInput("");
              }}
              className="flex items-center gap-1.5"
            >
              <select
                value={canvasKind}
                onChange={(e) =>
                  setCanvasKind(e.target.value as "decision" | "action" | "risk")
                }
                className="rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-2.5 py-1.5 text-[11px] text-zinc-700 dark:text-zinc-300"
              >
                <option value="decision">Decision</option>
                <option value="action">Action</option>
                <option value="risk">Risk</option>
              </select>
              <input
                value={canvasInput}
                onChange={(e) => setCanvasInput(e.target.value)}
                placeholder="Add canvas item..."
                className="flex-1 rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-surface-1 px-3 py-1.5 text-xs text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:border-brand-500/50 focus:outline-hidden"
              />
              <Button type="submit" size="xs" variant="secondary">
                <Plus className="h-3.5 w-3.5" />
              </Button>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
