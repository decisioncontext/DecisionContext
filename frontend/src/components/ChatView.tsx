"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowUpRight,
  Bot,
  CalendarPlus,
  Check,
  Hash,
  Lock,
  MessageSquare,
  Pencil,
  Plus,
  Radio,
  Search,
  Send,
  SmilePlus,
  Trash2,
  Users,
  Video,
  X,
  ChevronLeft,
} from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  ChatChannel,
  ChatMessage,
  ChatMessagePromoteResult,
  NodeType,
  Participant,
  Priority,
  WorkNodeSummary,
} from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Modal } from "@/components/ui/modal";
import { ParticipantAvatar } from "@/components/ui/avatar";
import { PeopleSearchNote, SearchField, usePeopleSearch } from "@/components/ui/people-search";
import { EmojiPicker, QUICK_REACTIONS } from "@/components/ui/emoji-picker";

const QUICK_EMOJIS = QUICK_REACTIONS.slice(0, 6);

/** `:shortcode:` → emoji, applied as the user types the closing colon. */
const SHORTCODES: Record<string, string> = {
  "+1": "👍", thumbsup: "👍", "-1": "👎", thumbsdown: "👎", heart: "❤️", fire: "🔥",
  tada: "🎉", rocket: "🚀", eyes: "👀", check: "✅", white_check_mark: "✅", x: "❌",
  joy: "😂", smile: "😄", grin: "😁", wink: "😉", thinking: "🤔", pray: "🙏",
  clap: "👏", wave: "👋", ok: "👌", muscle: "💪", warning: "⚠️", bug: "🐛",
  bulb: "💡", "100": "💯", party: "🥳", sob: "😭", cool: "😎", shrug: "🤷",
  sparkles: "✨", coffee: "☕", star: "⭐", zap: "⚡", raised_hands: "🙌",
};

function expandShortcodes(text: string): string {
  return text.replace(/:([a-z0-9_+-]+):/gi, (m, code: string) => SHORTCODES[code.toLowerCase()] ?? m);
}

/** True for short messages made only of emoji (rendered large, like other chat apps). */
function isEmojiOnly(text: string): boolean {
  const t = text.trim();
  if (!t || t.length > 24) return false;
  return /^(?:\p{Extended_Pictographic}|\p{Emoji_Modifier}|\uFE0F|\u200D|\s)+$/u.test(t);
}

function formatMsgTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

export function ChatView({
  channels,
  participants,
  workNodes,
  currentActor,
  actorOverride,
  onlineIds,
  typingByChannel,
  selectedChannelId,
  chatSignal,
  onSelectChannel,
  onSendTyping,
  onChannelsChanged,
  onStartHuddle,
  onScheduleMeetingFromChat,
  onPromoted,
  onOpenNode,
}: {
  channels: ChatChannel[];
  participants: Participant[];
  workNodes: WorkNodeSummary[];
  currentActor: Participant;
  actorOverride: string | null;
  onlineIds: string[];
  typingByChannel: Record<string, Record<string, number>>;
  selectedChannelId: string | null;
  chatSignal: number;
  onSelectChannel: (channelId: string) => void;
  onSendTyping: (channelId: string, isTyping: boolean) => void;
  onChannelsChanged: () => Promise<void>;
  onStartHuddle: (channelId: string) => Promise<void>;
  onScheduleMeetingFromChat: (channel: ChatChannel) => void;
  onPromoted: (res: ChatMessagePromoteResult) => Promise<void>;
  onOpenNode: (nodeId: string) => void;
}) {
  const [searchQuery, setSearchQuery] = useState("");
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loadingMessages, setLoadingMessages] = useState(false);

  const [composer, setComposer] = useState("");
  const [sending, setSending] = useState(false);
  const [mentionQuery, setMentionQuery] = useState<string | null>(null);
  const [mentionIdx, setMentionIdx] = useState(0);

  const [threadParent, setThreadParent] = useState<ChatMessage | null>(null);
  const [threadReplies, setThreadReplies] = useState<ChatMessage[]>([]);
  const [threadComposer, setThreadComposer] = useState("");

  const [editingMsgId, setEditingMsgId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState("");
  const [emojiMenuForId, setEmojiMenuForId] = useState<string | null>(null);

  const [newChannelOpen, setNewChannelOpen] = useState(false);
  const [newChannelKind, setNewChannelKind] = useState<"public" | "group">("public");
  const [newChannelName, setNewChannelName] = useState("");
  const [newChannelTopic, setNewChannelTopic] = useState("");
  const [newChannelMembers, setNewChannelMembers] = useState<string[]>([]);
  const [newChannelNodeId, setNewChannelNodeId] = useState<string>("");

  const [newDmOpen, setNewDmOpen] = useState(false);
  const teammates = useMemo(
    () => participants.filter((p) => p.id !== currentActor.id && p.is_active),
    [participants, currentActor.id]
  );
  const dmSearch = usePeopleSearch(teammates);
  const memberSearch = usePeopleSearch(teammates, newChannelMembers);

  const [promoteMsg, setPromoteMsg] = useState<ChatMessage | null>(null);
  const [promoteMode, setPromoteMode] = useState<"work_node" | "task">("work_node");
  const [promoteTitle, setPromoteTitle] = useState("");
  const [promoteNodeType, setPromoteNodeType] = useState<NodeType>("feature");
  const [promoteTargetNodeId, setPromoteTargetNodeId] = useState("");
  const [promotePriority, setPromotePriority] = useState<Priority>("p1");
  const [promoting, setPromoting] = useState(false);

  const [errorBanner, setErrorBanner] = useState<string | null>(null);
  const lastTypingSentRef = useRef<number>(0);
  const composerRef = useRef<HTMLTextAreaElement>(null);
  const [composerPickerOpen, setComposerPickerOpen] = useState(false);
  const [fullPickerForId, setFullPickerForId] = useState<string | null>(null);

  const participantMap = useMemo(
    () => new Map(participants.map((p) => [p.id, p])),
    [participants]
  );
  const onlineSet = useMemo(() => new Set(onlineIds), [onlineIds]);

  // Phones show either the channel list or one conversation; from `md` up both are visible.
  const [listOpen, setListOpen] = useState(false);
  const openChannel = (channelId: string) => {
    setListOpen(false);
    onSelectChannel(channelId);
  };

  const activeChannel = useMemo(
    () => channels.find((c) => c.id === selectedChannelId) || channels[0] || null,
    [channels, selectedChannelId]
  );

  const resolveChannelTitle = useCallback(
    (ch: ChatChannel): { label: string; peer: Participant | null } => {
      if (ch.kind === "dm") {
        const peerId =
          ch.member_ids.find((id) => id !== currentActor.id) || ch.member_ids[0];
        const peer = peerId ? participantMap.get(peerId) || null : null;
        return { label: peer?.name || ch.name || "Direct Message", peer };
      }
      return { label: ch.name, peer: null };
    },
    [currentActor.id, participantMap]
  );

  const loadMessages = useCallback(async () => {
    if (!activeChannel) {
      setMessages([]);
      return;
    }
    setLoadingMessages(true);
    try {
      const list = await api.getChannelMessages(actorOverride, activeChannel.id);
      setMessages(list);
      if (activeChannel.unread_count > 0) {
        await api.markChannelRead(actorOverride, activeChannel.id).catch(() => {});
        void onChannelsChanged();
      }
      if (threadParent) {
        const reps = await api.getChannelMessages(
          actorOverride,
          activeChannel.id,
          threadParent.id
        );
        setThreadReplies(reps);
      }
    } catch (err) {
      setErrorBanner(
        err instanceof Error ? err.message : "Failed loading messages"
      );
    } finally {
      setLoadingMessages(false);
    }
  }, [activeChannel, actorOverride, onChannelsChanged, threadParent]);

  useEffect(() => {
    if (!selectedChannelId && channels.length > 0) {
      openChannel(channels[0].id);
    }
  }, [channels, onSelectChannel, selectedChannelId]);

  useEffect(() => {
    void loadMessages();
  }, [activeChannel?.id, chatSignal]); // eslint-disable-line react-hooks/exhaustive-deps

  const mentionCandidates =
    mentionQuery !== null
      ? participants.filter(
          (p) =>
            p.is_active &&
            (p.handle.toLowerCase().includes(mentionQuery.toLowerCase()) ||
              p.name.toLowerCase().includes(mentionQuery.toLowerCase()))
        )
      : [];

  const handleComposerChange = (raw: string) => {
    const val = expandShortcodes(raw);
    setComposer(val);
    const match = val.match(/@([a-zA-Z0-9_-]*)$/);
    if (match) {
      setMentionQuery(match[1]);
      setMentionIdx(0);
    } else {
      setMentionQuery(null);
    }
    if (activeChannel && val.trim()) {
      const now = Date.now();
      if (now - lastTypingSentRef.current > 2000) {
        lastTypingSentRef.current = now;
        onSendTyping(activeChannel.id, true);
      }
    }
  };

  const insertEmoji = (emoji: string) => {
    const el = composerRef.current;
    const start = el?.selectionStart ?? composer.length;
    const end = el?.selectionEnd ?? composer.length;
    const next = composer.slice(0, start) + emoji + composer.slice(end);
    setComposer(next);
    requestAnimationFrame(() => {
      el?.focus();
      const pos = start + emoji.length;
      el?.setSelectionRange(pos, pos);
    });
  };

  const insertMention = (handle: string) => {
    setComposer((prev) => prev.replace(/@([a-zA-Z0-9_-]*)$/, `@${handle} `));
    setMentionQuery(null);
  };

  const handleSendMessage = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!activeChannel || !composer.trim() || sending) return;
    setSending(true);
    setErrorBanner(null);
    try {
      await api.sendChatMessage(actorOverride, activeChannel.id, composer.trim());
      setComposer("");
      setMentionQuery(null);
      onSendTyping(activeChannel.id, false);
      await Promise.all([loadMessages(), onChannelsChanged()]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed sending message");
    } finally {
      setSending(false);
    }
  };

  const openThread = async (parentMsg: ChatMessage) => {
    if (!activeChannel) return;
    setThreadParent(parentMsg);
    try {
      const reps = await api.getChannelMessages(
        actorOverride,
        activeChannel.id,
        parentMsg.id
      );
      setThreadReplies(reps);
    } catch {
      setThreadReplies([]);
    }
  };

  const handleSendThreadReply = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!activeChannel || !threadParent || !threadComposer.trim()) return;
    try {
      await api.sendChatMessage(
        actorOverride,
        activeChannel.id,
        threadComposer.trim(),
        threadParent.id
      );
      setThreadComposer("");
      const reps = await api.getChannelMessages(
        actorOverride,
        activeChannel.id,
        threadParent.id
      );
      setThreadReplies(reps);
      await loadMessages();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed sending reply");
    }
  };

  const handleSaveEdit = async (msgId: string) => {
    if (!editingText.trim()) return;
    try {
      await api.editChatMessage(actorOverride, msgId, editingText.trim());
      setEditingMsgId(null);
      setEditingText("");
      await loadMessages();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Edit failed");
    }
  };

  const handleDeleteMsg = async (msgId: string) => {
    try {
      await api.deleteChatMessage(actorOverride, msgId);
      await loadMessages();
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Delete failed");
    }
  };

  const handleToggleReaction = async (msgId: string, emoji: string) => {
    setEmojiMenuForId(null);
    setFullPickerForId(null);
    // Optimistic: show the reaction immediately, reconcile with the server after.
    const me = currentActor.id;
    setMessages((prev) =>
      prev.map((m) => {
        if (m.id !== msgId) return m;
        const reactions = { ...(m.reactions || {}) };
        const users = reactions[emoji] || [];
        const nextUsers = users.includes(me) ? users.filter((u) => u !== me) : [...users, me];
        if (nextUsers.length) reactions[emoji] = nextUsers;
        else delete reactions[emoji];
        return { ...m, reactions };
      })
    );
    try {
      await api.toggleChatReaction(actorOverride, msgId, emoji);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Reaction failed");
    } finally {
      await loadMessages();
    }
  };

  const handleCreateChannel = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newChannelName.trim()) return;
    setErrorBanner(null);
    try {
      const created = await api.createChatChannel(actorOverride, {
        kind: newChannelKind,
        name: newChannelName.trim(),
        topic: newChannelTopic.trim(),
        member_ids: newChannelMembers,
        linked_work_node_id: newChannelNodeId || null,
      });
      await onChannelsChanged();
      openChannel(created.id);
      setNewChannelOpen(false);
      setNewChannelName("");
      setNewChannelTopic("");
      setNewChannelMembers([]);
      setNewChannelNodeId("");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed creating channel");
    }
  };

  const handleStartDm = async (peerId: string) => {
    try {
      const dm = await api.createChatChannel(actorOverride, {
        kind: "dm",
        member_ids: [peerId],
      });
      await onChannelsChanged();
      openChannel(dm.id);
      setNewDmOpen(false);
      dmSearch.setQuery("");
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Failed opening DM");
    }
  };

  const handlePromoteSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!promoteMsg || promoting) return;
    setPromoting(true);
    setErrorBanner(null);
    try {
      const res = await api.promoteChatMessage(actorOverride, promoteMsg.id, {
        mode: promoteMode,
        title: promoteTitle.trim() || undefined,
        node_type: promoteNodeType,
        target_work_node_id:
          promoteMode === "task" ? promoteTargetNodeId || undefined : undefined,
        priority: promotePriority,
        include_thread: true,
      });
      setPromoteMsg(null);
      setPromoteTitle("");
      await Promise.all([loadMessages(), onPromoted(res)]);
    } catch (err) {
      setErrorBanner(err instanceof Error ? err.message : "Promotion failed");
    } finally {
      setPromoting(false);
    }
  };

  const qLower = searchQuery.trim().toLowerCase();
  const groupAndPublic = channels.filter(
    (c) => c.kind !== "dm" && (!qLower || c.name.toLowerCase().includes(qLower))
  );
  const directMessages = channels.filter((c) => {
    if (c.kind !== "dm") return false;
    const { label } = resolveChannelTitle(c);
    return !qLower || label.toLowerCase().includes(qLower);
  });

  const activeTypers = useMemo(() => {
    if (!activeChannel) return [];
    const map = typingByChannel[activeChannel.id] || {};
    const now = Date.now();
    return Object.entries(map)
      .filter(([pid, exp]) => pid !== currentActor.id && exp > now)
      .map(([pid]) => participantMap.get(pid)?.name || "Someone");
  }, [activeChannel, currentActor.id, participantMap, typingByChannel]);

  const activeTitleInfo = activeChannel ? resolveChannelTitle(activeChannel) : null;
  const isHumanAdmin =
    currentActor.kind === "human" &&
    (currentActor.role === "admin" ||
      currentActor.role === "owner" ||
      currentActor.clearance_level >= 4);

  return (
    <div className="relative flex h-full min-h-0">
      {/* Left Channel & DM List */}
      <aside
        className={cn(
          "w-full shrink-0 flex-col border-r border-zinc-200/70 dark:border-white/[0.06] bg-zinc-50/40 dark:bg-white/[0.015] md:flex md:w-[256px]",
          listOpen ? "flex" : "hidden"
        )}
      >
        <div className="p-3 border-b border-zinc-200/70 dark:border-white/[0.06]">
          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-zinc-400" />
            <input
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Find a channel or person"
              className="h-8 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-white dark:bg-zinc-900 pl-8 pr-2.5 text-xs text-zinc-900 dark:text-zinc-100 outline-hidden focus:border-indigo-500/50"
            />
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-2 space-y-4">
          {/* Channels Section */}
          <div>
            <div className="flex items-center justify-between px-2 pb-1">
              <span className="text-[10.5px] font-semibold uppercase tracking-wider text-zinc-400 dark:text-zinc-400">
                Channels
              </span>
              <button
                type="button"
                onClick={() => setNewChannelOpen(true)}
                className="rounded p-0.5 text-zinc-400 hover:bg-zinc-200/70 dark:hover:bg-white/[0.08] hover:text-zinc-800 dark:hover:text-zinc-100"
                title="Create Channel"
                aria-label="Create Channel"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="space-y-0.5">
              {groupAndPublic.map((ch) => {
                const selected = activeChannel?.id === ch.id;
                return (
                  <button
                    key={ch.id}
                    type="button"
                    onClick={() => {
                      setThreadParent(null);
                      openChannel(ch.id);
                    }}
                    className={cn(
                      "flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition-colors",
                      selected
                        ? "bg-zinc-900/[0.07] dark:bg-white/[0.09] text-zinc-950 dark:text-white font-medium"
                        : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.045]"
                    )}
                  >
                    {ch.kind === "group" ? (
                      <Lock className="h-3.5 w-3.5 shrink-0 text-amber-500/80" />
                    ) : (
                      <Hash className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
                    )}
                    <span className="truncate flex-1">{ch.name}</span>
                    {ch.active_huddle_room_id && (
                      <Radio className="h-3 w-3 shrink-0 text-emerald-500 animate-pulse" />
                    )}
                    {ch.unread_count > 0 && (
                      <span className="inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-indigo-500 px-1.5 text-[10px] font-semibold text-white">
                        {ch.unread_count}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Direct Messages Section */}
          <div>
            <div className="flex items-center justify-between px-2 pb-1">
              <span className="text-[10.5px] font-semibold uppercase tracking-wider text-zinc-400 dark:text-zinc-400">
                Direct Messages
              </span>
              <button
                type="button"
                onClick={() => setNewDmOpen(true)}
                className="rounded p-0.5 text-zinc-400 hover:bg-zinc-200/70 dark:hover:bg-white/[0.08] hover:text-zinc-800 dark:hover:text-zinc-100"
                title="New Direct Message"
                aria-label="New Direct Message"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </div>
            <div className="space-y-0.5">
              {directMessages.length === 0 ? (
                <button
                  type="button"
                  onClick={() => setNewDmOpen(true)}
                  className="w-full rounded-lg border border-dashed border-zinc-200 dark:border-white/[0.08] px-2.5 py-2 text-left text-[11.5px] text-zinc-500 hover:border-indigo-400/50 hover:text-zinc-800 dark:hover:text-zinc-200"
                >
                  + Start a 1:1 DM
                </button>
              ) : (
                directMessages.map((ch) => {
                  const selected = activeChannel?.id === ch.id;
                  const { label, peer } = resolveChannelTitle(ch);
                  const isOnline = peer ? onlineSet.has(peer.id) : false;
                  return (
                    <button
                      key={ch.id}
                      type="button"
                      onClick={() => {
                        setThreadParent(null);
                        openChannel(ch.id);
                      }}
                      className={cn(
                        "flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left text-xs transition-colors",
                        selected
                          ? "bg-zinc-900/[0.07] dark:bg-white/[0.09] text-zinc-950 dark:text-white font-medium"
                          : "text-zinc-600 dark:text-zinc-400 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.045]"
                      )}
                    >
                      <div className="relative shrink-0">
                        <ParticipantAvatar participant={peer || undefined} size="xs" />
                        <span
                          className={cn(
                            "absolute -bottom-0.5 -right-0.5 h-2 w-2 rounded-full ring-1 ring-white dark:ring-zinc-950",
                            peer?.kind === "agent"
                              ? "bg-indigo-500"
                              : isOnline
                              ? "bg-emerald-500"
                              : "bg-zinc-400"
                          )}
                        />
                      </div>
                      <span className="truncate flex-1">{label}</span>
                      {ch.active_huddle_room_id && (
                        <Radio className="h-3 w-3 shrink-0 text-emerald-500 animate-pulse" />
                      )}
                      {ch.unread_count > 0 && (
                        <span className="inline-flex h-4 min-w-[16px] items-center justify-center rounded-full bg-indigo-500 px-1.5 text-[10px] font-semibold text-white">
                          {ch.unread_count}
                        </span>
                      )}
                    </button>
                  );
                })
              )}
            </div>
          </div>
        </div>
      </aside>

      {/* Main Conversation Stream */}
      <div className={cn("flex-1 flex-col min-w-0 md:flex", listOpen ? "hidden" : "flex")}>
        <button
          type="button"
          onClick={() => setListOpen(true)}
          className="flex items-center gap-1 px-4 pt-3 text-xs font-medium text-zinc-600 dark:text-zinc-300 md:hidden"
        >
          <ChevronLeft className="h-4 w-4" /> Channels &amp; DMs
        </button>
        {activeChannel ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-200/70 dark:border-white/[0.06] px-5 py-3">
              <div className="min-w-0">
                <div className="flex items-center gap-2">
                  {activeChannel.kind === "dm" ? (
                    <ParticipantAvatar
                      participant={activeTitleInfo?.peer || undefined}
                      size="xs"
                    />
                  ) : activeChannel.kind === "group" ? (
                    <Lock className="h-4 w-4 text-amber-500" />
                  ) : (
                    <Hash className="h-4 w-4 text-zinc-400" />
                  )}
                  <h2 className="text-sm font-semibold text-zinc-950 dark:text-zinc-100 truncate">
                    {activeTitleInfo?.label}
                  </h2>
                  {activeChannel.kind === "dm" && activeTitleInfo?.peer && (
                    <Badge
                      tone={
                        activeTitleInfo.peer.kind === "agent"
                          ? "indigo"
                          : onlineSet.has(activeTitleInfo.peer.id)
                          ? "emerald"
                          : "neutral"
                      }
                    >
                      {activeTitleInfo.peer.kind === "agent"
                        ? "AI Worker"
                        : onlineSet.has(activeTitleInfo.peer.id)
                        ? "Online"
                        : "Offline"}
                    </Badge>
                  )}
                  {activeChannel.linked_work_node_id &&
                    activeChannel.linked_work_node_title && (
                      <button
                        type="button"
                        onClick={() =>
                          activeChannel.linked_work_node_id &&
                          onOpenNode(activeChannel.linked_work_node_id)
                        }
                        className="inline-flex items-center gap-1 rounded-full border border-indigo-500/25 bg-indigo-500/10 px-2 py-0.5 text-[10.5px] font-medium text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/20"
                      >
                        <ArrowUpRight className="h-3 w-3" />
                        {activeChannel.linked_work_node_title}
                      </button>
                    )}
                </div>
                {activeChannel.topic && (
                  <p className="mt-0.5 text-[11.5px] text-zinc-500 truncate">
                    {activeChannel.topic}
                  </p>
                )}
              </div>

              <div className="flex items-center gap-2 shrink-0">
                <Button
                  type="button"
                  size="xs"
                  variant="secondary"
                  onClick={() => onScheduleMeetingFromChat(activeChannel)}
                >
                  <CalendarPlus className="h-3.5 w-3.5" />
                  Schedule Meeting
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant={
                    activeChannel.active_huddle_room_id ? "emerald" : "primary"
                  }
                  onClick={() => void onStartHuddle(activeChannel.id)}
                >
                  <Video className="h-3.5 w-3.5" />
                  {activeChannel.active_huddle_room_id
                    ? "Join the call"
                    : "Start a call"}
                </Button>
              </div>
            </div>

            {errorBanner && (
              <div className="mx-5 mt-3 flex items-center justify-between rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
                <span>{errorBanner}</span>
                <button
                  type="button"
                  onClick={() => setErrorBanner(null)}
                  className="text-rose-500 hover:text-rose-700"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            {/* Message Feed */}
            <div className="flex-1 overflow-y-auto px-5 py-4 space-y-3">
              {loadingMessages && messages.length === 0 ? (
                <div className="py-12 text-center text-xs text-zinc-500">
                  Loading conversation...
                </div>
              ) : messages.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-zinc-200 dark:border-white/[0.08] p-8 text-center">
                  <MessageSquare className="mx-auto h-6 w-6 text-zinc-400" />
                  <p className="mt-2 text-xs font-medium text-zinc-700 dark:text-zinc-300">
                    Start the conversation
                  </p>
                  <p className="mt-1 text-[11px] text-zinc-500">
                    Mention teammates or <code className="font-mono">@guardrail</code> to ask about your projects, or turn any thread into a project.
                  </p>
                </div>
              ) : (
                messages.map((msg) => {
                  const author = msg.author_id
                    ? participantMap.get(msg.author_id)
                    : undefined;
                  const isDeleted = Boolean(msg.deleted_at);
                  const reactionEntries = Object.entries(msg.reactions || {});
                  const promotedNodeId =
                    typeof msg.metadata_json?.work_node_id === "string"
                      ? msg.metadata_json.work_node_id
                      : null;

                  return (
                    <div
                      key={msg.id}
                      className="group relative rounded-xl border border-transparent hover:border-zinc-200/70 dark:hover:border-white/[0.07] hover:bg-zinc-50/60 dark:hover:bg-white/[0.02] px-3 py-2.5 transition-colors"
                    >
                      <div className="flex items-start gap-2.5">
                        <ParticipantAvatar participant={author} size="sm" />
                        <div className="min-w-0 flex-1">
                          <div className="flex flex-wrap items-center gap-1.5">
                            <span className="text-xs font-semibold text-zinc-950 dark:text-zinc-100">
                              {author?.name || "System"}
                            </span>
                            {author?.kind === "agent" && (
                              <Badge tone="indigo">
                                <Bot className="h-2.5 w-2.5" /> AI
                              </Badge>
                            )}
                            <span className="text-[10.5px] text-zinc-400">
                              {formatMsgTime(msg.created_at)}
                            </span>
                            {msg.edited_at && !isDeleted && (
                              <span className="text-[10px] text-zinc-400">
                                (edited)
                              </span>
                            )}
                          </div>

                          {editingMsgId === msg.id ? (
                            <div className="mt-1.5 flex gap-2">
                              <input
                                value={editingText}
                                onChange={(e) => setEditingText(e.target.value)}
                                className="flex-1 rounded-lg border border-zinc-300 dark:border-white/[0.12] bg-white dark:bg-zinc-900 px-2.5 py-1 text-xs outline-hidden"
                              />
                              <Button
                                type="button"
                                size="xs"
                                variant="primary"
                                onClick={() => void handleSaveEdit(msg.id)}
                              >
                                <Check className="h-3 w-3" /> Save
                              </Button>
                              <Button
                                type="button"
                                size="xs"
                                variant="ghost"
                                onClick={() => setEditingMsgId(null)}
                              >
                                Cancel
                              </Button>
                            </div>
                          ) : isDeleted ? (
                            <p className="mt-0.5 text-xs italic text-zinc-400">
                              Message deleted
                            </p>
                          ) : (
                            <div
                              className={cn(
                                "mt-0.5 whitespace-pre-wrap text-zinc-800 dark:text-zinc-200",
                                isEmojiOnly(msg.body)
                                  ? "text-4xl leading-tight"
                                  : "text-[13px] leading-relaxed"
                              )}
                            >
                              {msg.body}
                            </div>
                          )}

                          {!isDeleted && msg.message_type === "huddle_started" && (
                            <button
                              type="button"
                              onClick={() => void onStartHuddle(activeChannel.id)}
                              className="mt-1.5 inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2.5 py-1 text-[11px] font-medium text-emerald-700 dark:text-emerald-300 hover:bg-emerald-500/20"
                            >
                              <Video className="h-3 w-3" /> Join the call
                            </button>
                          )}

                          {!isDeleted &&
                            msg.message_type === "promoted_node" &&
                            promotedNodeId && (
                              <button
                                type="button"
                                onClick={() => onOpenNode(promotedNodeId)}
                                className="mt-1.5 inline-flex items-center gap-1.5 rounded-lg border border-indigo-500/30 bg-indigo-500/10 px-2.5 py-1 text-[11px] font-medium text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/20"
                              >
                                <ArrowUpRight className="h-3 w-3" /> Open in
                                From your projects
                              </button>
                            )}

                          {!isDeleted &&
                            (reactionEntries.length > 0 || msg.reply_count > 0) && (
                              <div className="mt-2 flex flex-wrap items-center gap-1.5">
                                {reactionEntries.map(([emoji, users]) => {
                                  const reacted = users.includes(
                                    currentActor.id
                                  );
                                  const who = users
                                    .map((u) =>
                                      u === currentActor.id
                                        ? "You"
                                        : participantMap.get(u)?.name || "Someone"
                                    )
                                    .join(", ");
                                  return (
                                    <button
                                      key={emoji}
                                      type="button"
                                      title={`${who} reacted with ${emoji}`}
                                      onClick={() =>
                                        void handleToggleReaction(msg.id, emoji)
                                      }
                                      className={cn(
                                        "inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] transition-colors",
                                        reacted
                                          ? "border-indigo-500/40 bg-indigo-500/15 text-indigo-700 dark:text-indigo-300"
                                          : "border-zinc-200 dark:border-white/[0.1] bg-white/70 dark:bg-white/[0.04] text-zinc-600 dark:text-zinc-300"
                                      )}
                                    >
                                      <span>{emoji}</span>
                                      <span className="font-mono text-[10px]">
                                        {users.length}
                                      </span>
                                    </button>
                                  );
                                })}
                                {msg.reply_count > 0 && (
                                  <button
                                    type="button"
                                    onClick={() => void openThread(msg)}
                                    className="inline-flex items-center gap-1 rounded-full border border-zinc-200 dark:border-white/[0.1] px-2 py-0.5 text-[11px] font-medium text-indigo-600 dark:text-indigo-300 hover:bg-indigo-500/10"
                                  >
                                    <MessageSquare className="h-3 w-3" />
                                    {msg.reply_count}{" "}
                                    {msg.reply_count === 1 ? "reply" : "replies"}
                                  </button>
                                )}
                              </div>
                            )}
                        </div>
                      </div>

                      {/* Hover Message Actions */}
                      {!isDeleted && editingMsgId !== msg.id && (
                        <div
                          className={cn(
                            "absolute right-2.5 top-2 items-center gap-0.5 rounded-lg border border-zinc-200/80 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-1 py-0.5 shadow-xs",
                            emojiMenuForId === msg.id || fullPickerForId === msg.id
                              ? "flex"
                              : "hidden group-hover:flex"
                          )}
                        >
                          <div className="relative">
                            <button
                              type="button"
                              onClick={() =>
                                setEmojiMenuForId((cur) =>
                                  cur === msg.id ? null : msg.id
                                )
                              }
                              className="rounded p-1 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-white/[0.08] hover:text-zinc-900 dark:hover:text-zinc-100"
                              title="React"
                              aria-label="React to message"
                            >
                              <SmilePlus className="h-3.5 w-3.5" />
                            </button>
                            {emojiMenuForId === msg.id && (
                              <div className="absolute right-0 top-7 z-20 flex items-center gap-1 rounded-xl border border-zinc-200 dark:border-white/[0.12] bg-white dark:bg-zinc-900 p-1.5 shadow-lg">
                                {QUICK_EMOJIS.map((em) => (
                                  <button
                                    key={em}
                                    type="button"
                                    onClick={() =>
                                      void handleToggleReaction(msg.id, em)
                                    }
                                    className="rounded-lg px-1.5 py-0.5 text-base transition-transform hover:scale-125 hover:bg-zinc-100 dark:hover:bg-white/[0.08]"
                                  >
                                    {em}
                                  </button>
                                ))}
                                <button
                                  type="button"
                                  onClick={() => {
                                    setEmojiMenuForId(null);
                                    setFullPickerForId(msg.id);
                                  }}
                                  className="rounded-lg p-1 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-white/[0.08]"
                                  title="More emoji"
                                  aria-label="More emoji"
                                >
                                  <SmilePlus className="h-3.5 w-3.5" />
                                </button>
                              </div>
                            )}
                            {fullPickerForId === msg.id && (
                              <EmojiPicker
                                className="absolute right-0 top-7"
                                onSelect={(em) => void handleToggleReaction(msg.id, em)}
                                onClose={() => setFullPickerForId(null)}
                              />
                            )}
                          </div>
                          <button
                            type="button"
                            onClick={() => void openThread(msg)}
                            className="rounded p-1 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-white/[0.08] hover:text-zinc-900 dark:hover:text-zinc-100"
                            title="Reply in thread"
                            aria-label="Reply in thread"
                          >
                            <MessageSquare className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setPromoteMsg(msg);
                              setPromoteMode("work_node");
                              setPromoteTitle(
                                msg.body.split("\n")[0].slice(0, 80)
                              );
                              setPromoteTargetNodeId(
                                activeChannel.linked_work_node_id ||
                                  workNodes[0]?.id ||
                                  ""
                              );
                            }}
                            className="rounded p-1 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-white/[0.08] hover:text-indigo-500"
                            title="Turn this into a project or task"
                            aria-label="Turn this into a project or task"
                          >
                            <ArrowUpRight className="h-3.5 w-3.5" />
                          </button>
                          {msg.author_id === currentActor.id && (
                            <button
                              type="button"
                              onClick={() => {
                                setEditingMsgId(msg.id);
                                setEditingText(msg.body);
                              }}
                              className="rounded p-1 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-white/[0.08]"
                              title="Edit"
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </button>
                          )}
                          {(msg.author_id === currentActor.id || isHumanAdmin) && (
                            <button
                              type="button"
                              onClick={() => void handleDeleteMsg(msg.id)}
                              className="rounded p-1 text-zinc-500 hover:bg-rose-500/15 hover:text-rose-500"
                              title="Delete"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>

            {/* Typing & Composer */}
            <div className="border-t border-zinc-200/70 dark:border-white/[0.06] px-5 py-3">
              {activeTypers.length > 0 && (
                <div className="mb-1.5 text-[11px] text-zinc-500">
                  {activeTypers.join(", ")}{" "}
                  {activeTypers.length === 1 ? "is" : "are"} typing...
                </div>
              )}
              <div className="relative">
                {mentionQuery !== null && mentionCandidates.length > 0 && (
                  <div className="absolute bottom-full left-0 mb-2 w-72 rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 p-1 shadow-xl z-20">
                    {mentionCandidates.slice(0, 6).map((p, idx) => (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => insertMention(p.handle)}
                        className={cn(
                          "flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs",
                          idx === mentionIdx
                            ? "bg-indigo-500/15 text-indigo-600 dark:text-indigo-300"
                            : "text-zinc-700 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-white/[0.06]"
                        )}
                      >
                        <ParticipantAvatar participant={p} size="xs" />
                        <span className="font-medium">{p.name}</span>
                        <span className="font-mono text-[10px] text-zinc-400">
                          @{p.handle}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
                <form onSubmit={handleSendMessage} className="flex items-end gap-2">
                  <div className="relative self-stretch flex items-end">
                    <button
                      type="button"
                      onClick={() => setComposerPickerOpen((v) => !v)}
                      className="mb-1 rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100 dark:hover:bg-white/[0.08] hover:text-zinc-900 dark:hover:text-zinc-100"
                      title="Insert emoji (or type :shortcode:)"
                      aria-label="Insert emoji"
                    >
                      <SmilePlus className="h-4 w-4" />
                    </button>
                    {composerPickerOpen && (
                      <EmojiPicker
                        className="absolute bottom-full left-0 mb-2"
                        onSelect={(em) => {
                          insertEmoji(em);
                          setComposerPickerOpen(false);
                        }}
                        onClose={() => setComposerPickerOpen(false)}
                      />
                    )}
                  </div>
                  <textarea
                    ref={composerRef}
                    rows={2}
                    value={composer}
                    onChange={(e) => handleComposerChange(e.target.value)}
                    onKeyDown={(e) => {
                      if (mentionQuery !== null && mentionCandidates.length > 0) {
                        if (e.key === "ArrowDown") {
                          e.preventDefault();
                          setMentionIdx((i) => (i + 1) % mentionCandidates.length);
                          return;
                        }
                        if (e.key === "ArrowUp") {
                          e.preventDefault();
                          setMentionIdx(
                            (i) =>
                              (i - 1 + mentionCandidates.length) %
                              mentionCandidates.length
                          );
                          return;
                        }
                        if (e.key === "Enter" || e.key === "Tab") {
                          e.preventDefault();
                          insertMention(mentionCandidates[mentionIdx].handle);
                          return;
                        }
                      }
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        void handleSendMessage();
                      }
                    }}
                    placeholder={`Message ${
                      activeChannel.kind === "dm"
                        ? activeTitleInfo?.label
                        : `#${activeChannel.name}`
                    } — use @handle or @guardrail`}
                    className="flex-1 resize-none rounded-xl border border-zinc-200/90 dark:border-white/[0.09] bg-white dark:bg-zinc-900 px-3 py-2 text-xs text-zinc-900 dark:text-zinc-100 outline-hidden focus:border-indigo-500/50"
                  />
                  <Button
                    type="submit"
                    variant="primary"
                    disabled={!composer.trim() || sending}
                  >
                    <Send className="h-3.5 w-3.5" />
                    Send
                  </Button>
                </form>
              </div>
            </div>
          </>
        ) : (
          <div className="flex flex-1 items-center justify-center text-xs text-zinc-500">
            Select or create a channel to start chatting.
          </div>
        )}
      </div>

      {/* Right Slide-Over Thread Drawer */}
      {threadParent && (
        <aside className="absolute inset-0 z-10 flex shrink-0 flex-col border-zinc-200/70 dark:border-white/[0.06] bg-surface-1 lg:static lg:w-[340px] lg:border-l lg:bg-zinc-50/40 lg:dark:bg-white/[0.015]">
          <div className="flex items-center justify-between border-b border-zinc-200/70 dark:border-white/[0.06] px-4 py-3">
            <span className="text-xs font-semibold text-zinc-950 dark:text-zinc-100">
              Thread
            </span>
            <button
              type="button"
              onClick={() => setThreadParent(null)}
              className="rounded p-1 text-zinc-400 hover:text-zinc-800 dark:hover:text-zinc-100"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
          <div className="flex-1 overflow-y-auto p-4 space-y-3">
            <div className="rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-white dark:bg-zinc-900 p-3">
              <div className="text-[11px] font-semibold text-zinc-900 dark:text-zinc-100">
                {participantMap.get(threadParent.author_id || "")?.name || "System"}
              </div>
              <p className="mt-1 text-xs text-zinc-700 dark:text-zinc-300 whitespace-pre-wrap">
                {threadParent.body}
              </p>
            </div>
            {threadReplies.map((rep) => (
              <div key={rep.id} className="flex items-start gap-2 text-xs">
                <ParticipantAvatar
                  participant={participantMap.get(rep.author_id || "")}
                  size="xs"
                />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-1.5">
                    <span className="font-semibold text-zinc-900 dark:text-zinc-100">
                      {participantMap.get(rep.author_id || "")?.name || "System"}
                    </span>
                    <span className="text-[10px] text-zinc-400">
                      {formatMsgTime(rep.created_at)}
                    </span>
                  </div>
                  <p className="mt-0.5 text-zinc-700 dark:text-zinc-300 whitespace-pre-wrap">
                    {rep.deleted_at ? "Deleted" : rep.body}
                  </p>
                </div>
              </div>
            ))}
          </div>
          <form
            onSubmit={handleSendThreadReply}
            className="flex gap-2 border-t border-zinc-200/70 dark:border-white/[0.06] p-3"
          >
            <input
              value={threadComposer}
              onChange={(e) => setThreadComposer(e.target.value)}
              placeholder="Reply in thread..."
              className="flex-1 rounded-lg border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-2.5 py-1.5 text-xs outline-hidden"
            />
            <Button type="submit" size="xs" variant="primary" disabled={!threadComposer.trim()}>
              Reply
            </Button>
          </form>
        </aside>
      )}

      {/* New Channel Modal */}
      <Modal
        open={newChannelOpen}
        onClose={() => setNewChannelOpen(false)}
        title="Create Channel"
        subtitle="Create a public workspace channel or private group conversation."
      >
        <form onSubmit={handleCreateChannel} className="space-y-3 text-xs">
          <div className="flex gap-2">
            {(["public", "group"] as const).map((k) => (
              <button
                key={k}
                type="button"
                onClick={() => setNewChannelKind(k)}
                className={cn(
                  "flex-1 rounded-xl border px-3 py-2 font-medium transition-colors",
                  newChannelKind === k
                    ? "border-indigo-500/40 bg-indigo-500/10 text-indigo-600 dark:text-indigo-300"
                    : "border-zinc-200 dark:border-white/[0.09] text-zinc-500"
                )}
              >
                {k === "public" ? "# Public Channel" : "Private Group Chat"}
              </button>
            ))}
          </div>
          <div>
            <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
              Channel Name
            </label>
            <input
              required
              value={newChannelName}
              onChange={(e) => setNewChannelName(e.target.value)}
              placeholder={newChannelKind === "public" ? "engineering-ops" : "Release War Room"}
              className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
            />
          </div>
          <div>
            <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
              Topic (optional)
            </label>
            <input
              value={newChannelTopic}
              onChange={(e) => setNewChannelTopic(e.target.value)}
              placeholder="What is this channel for?"
              className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
            />
          </div>
          <div>
            <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
              Project (optional)
            </label>
            <select
              value={newChannelNodeId}
              onChange={(e) => setNewChannelNodeId(e.target.value)}
              className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
            >
              <option value="">None</option>
              {workNodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.title}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="mb-1.5 block font-medium text-zinc-600 dark:text-zinc-300">
              Members
            </label>
            <SearchField
              value={memberSearch.query}
              onChange={memberSearch.setQuery}
              placeholder="Find people by name or handle"
              className="mb-2"
            />
            <div className="flex flex-wrap gap-1.5 max-h-36 overflow-y-auto">
              {memberSearch.visible
                .map((p) => {
                  const selected = newChannelMembers.includes(p.id);
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() =>
                        setNewChannelMembers((prev) =>
                          prev.includes(p.id)
                            ? prev.filter((id) => id !== p.id)
                            : [...prev, p.id]
                        )
                      }
                      className={cn(
                        "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px]",
                        selected
                          ? "border-indigo-500/40 bg-indigo-500/15 text-indigo-600 dark:text-indigo-300"
                          : "border-zinc-200 dark:border-white/[0.1] text-zinc-600 dark:text-zinc-300"
                      )}
                    >
                      <Users className="h-3 w-3" />
                      {p.name}
                    </button>
                  );
                })}
              <PeopleSearchNote shown={memberSearch.visible.length} hiddenCount={memberSearch.hiddenCount} />
            </div>
          </div>
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="ghost" onClick={() => setNewChannelOpen(false)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary">
              Create Channel
            </Button>
          </div>
        </form>
      </Modal>

      {/* New DM Picker Modal */}
      <Modal
        open={newDmOpen}
        onClose={() => setNewDmOpen(false)}
        title="Start Direct Message"
        subtitle="Message any teammate or AI worker in this workspace."
      >
        <SearchField
          autoFocus
          value={dmSearch.query}
          onChange={dmSearch.setQuery}
          placeholder="Find people by name or handle"
          className="mb-3"
        />
        <div className="space-y-1.5 max-h-80 overflow-y-auto text-xs">
          {dmSearch.visible
            .map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => void handleStartDm(p.id)}
                className="flex w-full items-center justify-between rounded-xl border border-zinc-200/70 dark:border-white/[0.08] px-3 py-2 hover:bg-zinc-50 dark:hover:bg-white/[0.04]"
              >
                <div className="flex items-center gap-2.5">
                  <ParticipantAvatar participant={p} size="sm" />
                  <div className="text-left">
                    <div className="font-semibold text-zinc-900 dark:text-zinc-100">
                      {p.name}
                    </div>
                    <div className="text-[11px] text-zinc-500">
                      @{p.handle} · {p.title}
                    </div>
                  </div>
                </div>
                <Badge
                  tone={
                    p.kind === "agent"
                      ? "indigo"
                      : onlineSet.has(p.id)
                      ? "emerald"
                      : "neutral"
                  }
                >
                  {p.kind === "agent" ? "AI" : onlineSet.has(p.id) ? "Online" : "Offline"}
                </Badge>
              </button>
            ))}
          <PeopleSearchNote shown={dmSearch.visible.length} hiddenCount={dmSearch.hiddenCount} />
        </div>
      </Modal>

      {/* Promote Message Modal */}
      <Modal
        open={Boolean(promoteMsg)}
        onClose={() => setPromoteMsg(null)}
        title="Turn this into work"
        subtitle="Turn this conversation into a project or a task."
      >
        <form onSubmit={handlePromoteSubmit} className="space-y-3 text-xs">
          <div className="flex gap-2">
            {(["work_node", "task"] as const).map((m) => (
              <button
                key={m}
                type="button"
                onClick={() => setPromoteMode(m)}
                className={cn(
                  "flex-1 rounded-xl border px-3 py-2 font-medium",
                  promoteMode === m
                    ? "border-indigo-500/40 bg-indigo-500/10 text-indigo-600 dark:text-indigo-300"
                    : "border-zinc-200 dark:border-white/[0.09] text-zinc-500"
                )}
              >
                {m === "work_node" ? "New project" : "New task"}
              </button>
            ))}
          </div>
          <div>
            <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
              Title
            </label>
            <input
              required
              value={promoteTitle}
              onChange={(e) => setPromoteTitle(e.target.value)}
              className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
            />
          </div>
          {promoteMode === "work_node" ? (
            <div className="grid grid-cols-2 gap-2.5">
              <div>
                <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                  Type
                </label>
                <select
                  value={promoteNodeType}
                  onChange={(e) => setPromoteNodeType(e.target.value as NodeType)}
                  className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
                >
                  <option value="feature">Feature</option>
                  <option value="project">Project</option>
                  <option value="incident">Incident</option>
                  <option value="decision">Decision</option>
                  <option value="client">Client</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                  Priority
                </label>
                <select
                  value={promotePriority}
                  onChange={(e) => setPromotePriority(e.target.value as Priority)}
                  className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
                >
                  <option value="p0">P0</option>
                  <option value="p1">P1</option>
                  <option value="p2">P2</option>
                  <option value="p3">P3</option>
                </select>
              </div>
            </div>
          ) : (
            <div>
              <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                Project
              </label>
              <select
                required
                value={promoteTargetNodeId}
                onChange={(e) => setPromoteTargetNodeId(e.target.value)}
                className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
              >
                {workNodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.title}
                  </option>
                ))}
              </select>
            </div>
          )}
          <div className="flex justify-end gap-2 pt-2">
            <Button type="button" variant="ghost" onClick={() => setPromoteMsg(null)}>
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={promoting}>
              {promoting ? "Creating…" : "Create"}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
