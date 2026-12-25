"use client";

import { useCallback, useEffect, useRef, useState, useMemo } from "react";
import { api } from "@/lib/api";
import { useRealtime } from "@/lib/useRealtime";
import {
  addEventToScope,
  compareFocusItems,
  emptyScope,
  MAX_NODES_PER_REFRESH,
  scopeIsEmpty,
} from "@/lib/liveUpdates";
import {
  installSoundUnlock,
  playMessageSound,
  setSoundsMuted,
  soundsMuted,
  startRing,
  stopRing,
} from "@/lib/sounds";
import type {
  AuthSession,
  ChatChannel,
  ExecutionTask,
  FocusFeedItem,
  LiveRoomSession,
  MCPToolDescriptor,
  NodeType,
  Priority,
  ScheduledMeeting,
  WorkNodeDetail,
  WorkspaceBootstrap,
  WorkspaceSettings,
} from "@/lib/types";
import { AuthScreen } from "@/components/AuthScreen";
import { Sidebar } from "@/components/Sidebar";
import { TopBar } from "@/components/TopBar";
import { FocusFeedView } from "@/components/FocusFeedView";
import { ChatView } from "@/components/ChatView";
import { isMeetingOver, MeetingsView, type MeetingDraftSeed } from "@/components/MeetingsView";
import { TasksView } from "@/components/TasksView";
import { WorkNodeWorkspace } from "@/components/WorkNodeWorkspace";
import { canClearGates, count } from "@/lib/utils";
import { buildStories, explainPending } from "@/lib/story";
import { CatchUpPanel } from "@/components/CatchUpPanel";
import { clearSpecDrafts } from "@/components/RichSpecEditor";
import { StateGraphView } from "@/components/StateGraphView";
import { LiveRoomOverlay } from "@/components/LiveRoomOverlay";
import { ExternalBridgeDrawer } from "@/components/ExternalBridgeDrawer";
import { CommandPaletteModal } from "@/components/CommandPaletteModal";
import { CreateNodeModal } from "@/components/CreateNodeModal";
import { SettingsModal } from "@/components/SettingsModal";

export function AppShell() {
  const [authChecked, setAuthChecked] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [inviteToken, setInviteToken] = useState<string | null>(null);
  const [resetToken, setResetToken] = useState<string | null>(null);
  const [serverAway, setServerAway] = useState(false);
  const [actorOverride, setActorOverride] = useState<string | null>(null);

  const [theme, setTheme] = useState<"dark" | "light">("light");
  const [bootstrap, setBootstrap] = useState<WorkspaceBootstrap | null>(null);
  const [settings, setSettings] = useState<WorkspaceSettings | null>(null);
  const [focusItems, setFocusItems] = useState<FocusFeedItem[]>([]);
  const [workspaceTasks, setWorkspaceTasks] = useState<ExecutionTask[]>([]);
  const [channels, setChannels] = useState<ChatChannel[]>([]);
  const [meetings, setMeetings] = useState<ScheduledMeeting[]>([]);
  const [onlineIds, setOnlineIds] = useState<string[]>([]);
  const [typingByChannel, setTypingByChannel] = useState<
    Record<string, Record<string, number>>
  >({});
  const [selectedChannelId, setSelectedChannelId] = useState<string | null>(
    null
  );
  const [chatSignal, setChatSignal] = useState(0);
  const [meetingDraftSeed, setMeetingDraftSeed] =
    useState<MeetingDraftSeed | null>(null);
  const [activeView, setActiveView] = useState<
    "focus" | "chat" | "meetings" | "tasks" | "node" | "graph"
  >("focus");
  const [navOpen, setNavOpen] = useState(false);
  const closeNav = useCallback(() => setNavOpen(false), []);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [nodeDetail, setNodeDetail] = useState<WorkNodeDetail | null>(null);
  const [mcpTools, setMcpTools] = useState<MCPToolDescriptor[]>([]);
  const [activeRoom, setActiveRoom] = useState<LiveRoomSession | null>(null);
  // The room this user explicitly joined. Refreshes only ever update this room;
  // other active rooms in the workspace are announced (ring + banner), never auto-opened.
  const joinedRoomIdRef = useRef<string | null>(null);
  const [incomingCall, setIncomingCall] = useState<{
    roomId: string;
    title: string;
    startedBy: string;
    chatChannelId: string | null;
    meetingId: string | null;
    workNodeId: string | null;
  } | null>(null);
  const [soundsOn, setSoundsOn] = useState(true);
  useEffect(() => {
    setSoundsOn(!soundsMuted());
    installSoundUnlock();
    return () => stopRing();
  }, []);

  const enterRoom = useCallback((room: LiveRoomSession) => {
    joinedRoomIdRef.current = room.id;
    setActiveRoom(room);
    setIncomingCall((c) => (c?.roomId === room.id ? null : c));
    stopRing();
  }, []);
  const leaveRoom = useCallback(() => {
    joinedRoomIdRef.current = null;
    setActiveRoom(null);
  }, []);

  const [queryOpen, setQueryOpen] = useState(false);
  const [bridgeOpen, setBridgeOpen] = useState(false);
  const [unmatchedEmails, setUnmatchedEmails] = useState(0);
  const [createNodeOpen, setCreateNodeOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsInitialTab, setSettingsInitialTab] = useState<
    "ai" | "email" | "team" | "mcp" | "devices" | "workspace" | "account"
  >("ai");
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [toast, setToast] = useState<string | null>(null);

  const pendingDeepLinkRef = useRef<{
    nodeId: string | null;
    joinRoom: boolean;
    roomId?: string | null;
  } | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => {
      setToast((prev) => (prev === msg ? null : prev));
    }, 3500);
  }, []);

  /** Returns what to tell the reviewer. */
  const declineOrSendBack = async (mutationId: string, note?: string, sendBack?: boolean) => {
    if (!sendBack || !note) {
      await api.rejectMutation(actorOverride, mutationId, note);
      return "Declined. Nothing was changed";
    }
    const task = await api.sendBackMutation(actorOverride, mutationId, note);
    const person = bootstrap?.participants.find((p) => p.id === task.assignee_id);
    return `Now a task for ${person?.name ?? "the team"}`;
  };

  const handleSignOut = useCallback(() => {
    void api.authLogout().catch(() => {});
    clearSpecDrafts();
    setAuthenticated(false);
    setActorOverride(null);
    setBootstrap(null);
    setSettings(null);
    setFocusItems([]);
    setWorkspaceTasks([]);
    setChannels([]);
    setMeetings([]);
    setOnlineIds([]);
    setSelectedChannelId(null);
    setNodeDetail(null);
    setSelectedNodeId(null);
    leaveRoom();
    setIncomingCall(null);
    stopRing();
    setActiveView("focus");
  }, []);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const params = new URLSearchParams(window.location.search);
    const inv = params.get("invite");
    const nodeParam = params.get("node");
    const roomParam = params.get("room");
    if (inv) setInviteToken(inv);
    const reset = params.get("reset");
    if (reset) setResetToken(reset);
    if (nodeParam || roomParam) {
      // "Copy Link" gives ?node=..&room=.. for node rooms and just ?room=.. for
      // huddles and meeting rooms.
      pendingDeepLinkRef.current = {
        nodeId: nodeParam,
        joinRoom: Boolean(roomParam),
        roomId: roomParam,
      };
    }

    if (inv || reset) {
      setAuthChecked(true);
      return;
    }

    let retry: ReturnType<typeof setTimeout> | undefined;
    const check = () =>
      api
        .authMe()
        .then(() => {
          setAuthenticated(true);
          setAuthChecked(true);
        })
        .catch((err: { status?: number }) => {
          if (err.status === 401) {
            setAuthenticated(false);
            setAuthChecked(true);
          } else {
            // The server is away, which says nothing about who is signed in.
            setServerAway(true);
            retry = setTimeout(check, 2000);
          }
        });
    void check();
    return () => clearTimeout(retry);
  }, []);

  /** Keep the joined room's data fresh; close the call panel once that room ends. */
  const syncJoinedRoom = (rooms: (LiveRoomSession | null | undefined)[]) => {
    const joinedId = joinedRoomIdRef.current;
    const current = joinedId ? rooms.find((r) => r?.id === joinedId) : undefined;
    if (current) {
      setActiveRoom(current);
    } else {
      joinedRoomIdRef.current = null;
      setActiveRoom(null);
    }
  };

  const refreshAll = useCallback(
    async (
      targetOverride: string | null = actorOverride,
      targetNodeId: string | null = selectedNodeId
    ) => {
      const [ws, ff, tasksList, mcp, cfg, chList, mtgList, pres, mail] =
        await Promise.all([
          api.getWorkspace(targetOverride),
          api.getFocusFeed(targetOverride),
          api.listTasks(targetOverride),
          api.listMcpTools(targetOverride),
          api.getSettings(targetOverride),
          api.listChatChannels(targetOverride).catch(() => [] as ChatChannel[]),
          api.listMeetings(targetOverride).catch(() => [] as ScheduledMeeting[]),
          api
            .getChatPresence(targetOverride)
            .catch(() => ({ online_participant_ids: [] as string[] })),
          api.listUnmatchedEmails(targetOverride).catch(() => []),
        ]);
      setUnmatchedEmails(mail.length);
      setBootstrap(ws);
      setFocusItems(ff.items);
      setWorkspaceTasks(tasksList);
      setMcpTools(mcp.tools);
      setSettings(cfg);
      setChannels(chList);
      setMeetings(mtgList);
      setOnlineIds(pres.online_participant_ids || []);

      if (pendingDeepLinkRef.current) {
        const dl = pendingDeepLinkRef.current;
        pendingDeepLinkRef.current = null;
        if (!dl.nodeId && dl.roomId) {
          try {
            const linked = await api.getLiveRoom(targetOverride, dl.roomId);
            if (linked.status !== "active") {
              showToast("That call has already ended");
            } else {
              // Join through the room's home so the server adds you as a participant.
              const room = linked.chat_channel_id
                ? await api.startChannelHuddle(targetOverride, linked.chat_channel_id)
                : linked.meeting_id
                  ? await api.joinMeetingRoom(targetOverride, linked.meeting_id)
                  : linked.work_node_id
                    ? await api.startOrJoinLiveRoom(targetOverride, linked.work_node_id)
                    : linked;
              enterRoom(room);
            }
          } catch {
            showToast("You don't have access to that call, or it no longer exists");
          }
        }
        if (dl.nodeId && ws.work_nodes.some((n) => n.id === dl.nodeId)) {
          targetNodeId = dl.nodeId;
          setSelectedNodeId(dl.nodeId);
          setActiveView("node");
          if (dl.joinRoom) {
            const room = await api.startOrJoinLiveRoom(targetOverride, dl.nodeId);
            enterRoom(room);
          }
        }
      }

      const nodeStillAllowed = targetNodeId
        ? ws.work_nodes.some((n) => n.id === targetNodeId)
        : false;

      if (nodeStillAllowed && targetNodeId) {
        const detail = await api.getWorkNodeDetail(targetOverride, targetNodeId);
        setNodeDetail(detail);
        syncJoinedRoom([detail.active_live_room, ...ws.active_live_rooms]);
      } else {
        setNodeDetail(null);
        if (targetNodeId && !nodeStillAllowed) {
          setSelectedNodeId(ws.work_nodes[0]?.id || null);
          setActiveView("focus");
        }
        syncJoinedRoom(ws.active_live_rooms);
      }
    },
    [actorOverride, selectedNodeId]
  );

  // Latest values for timers and in-flight requests, which outlive a render.
  const selectedNodeIdRef = useRef(selectedNodeId);
  selectedNodeIdRef.current = selectedNodeId;
  const actorOverrideRef = useRef(actorOverride);
  actorOverrideRef.current = actorOverride;
  const refreshAllRef = useRef(refreshAll);
  refreshAllRef.current = refreshAll;

  const refreshChannels = useCallback(async () => {
    const actor = actorOverrideRef.current;
    const list = await api.listChatChannels(actor);
    if (actorOverrideRef.current === actor) setChannels(list);
  }, []);

  const pendingScopeRef = useRef(emptyScope());
  const flushTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const flushingRef = useRef(false);
  const flushFailuresRef = useRef(0);

  const flushUpdates = useCallback(async () => {
    flushTimerRef.current = null;
    const scope = pendingScopeRef.current;
    pendingScopeRef.current = emptyScope();
    const actor = actorOverrideRef.current;
    const isCurrent = () => actorOverrideRef.current === actor;
    const reloadAll = () =>
      refreshAllRef.current(actor, selectedNodeIdRef.current);

    if (scope.all || scope.nodeIds.size > MAX_NODES_PER_REFRESH) {
      await reloadAll();
      return;
    }

    const work: Promise<unknown>[] = [];
    if (scope.channels) work.push(refreshChannels());
    if (scope.meetings) {
      work.push(
        api.listMeetings(actor).then((list) => {
          if (isCurrent()) setMeetings(list);
        })
      );
    }
    const roomId = joinedRoomIdRef.current;
    if (scope.room && roomId) {
      work.push(
        api.getLiveRoom(actor, roomId).then((room) => {
          if (joinedRoomIdRef.current !== roomId) return;
          syncJoinedRoom([room.status === "active" ? room : null]);
        })
      );
    }
    if (scope.nodeIds.size > 0) {
      const ids = [...scope.nodeIds];
      const openId = selectedNodeIdRef.current;
      work.push(
        (async () => {
          const [live, detail] = await Promise.all([
            Promise.all(ids.map((id) => api.getWorkNodeLive(actor, id))),
            openId && scope.nodeIds.has(openId)
              ? api.getWorkNodeDetail(actor, openId)
              : null,
          ]);
          if (!isCurrent()) return;
          const byId = new Map(live.map((l) => [l.node.id, l.node]));
          setBootstrap((prev) =>
            prev && {
              ...prev,
              work_nodes: [
                ...prev.work_nodes.map((n) => byId.get(n.id) || n),
                // Newly visible to this person, e.g. after an access change.
                ...live
                  .map((l) => l.node)
                  .filter((n) => !prev.work_nodes.some((p) => p.id === n.id)),
              ],
            }
          );
          setFocusItems((prev) =>
            [
              ...prev.filter((i) => !byId.has(i.work_node_id)),
              ...live.flatMap((l) => l.focus_items),
            ].sort(compareFocusItems)
          );
          setWorkspaceTasks((prev) =>
            [
              ...prev.filter((t) => !byId.has(t.work_node_id)),
              ...live.flatMap((l) => l.tasks),
            ].sort((a, b) => b.created_at.localeCompare(a.created_at))
          );
          if (detail && selectedNodeIdRef.current === openId) setNodeDetail(detail);
        })()
      );
    }
    const results = await Promise.allSettled(work);
    // A node may have been deleted or become restricted meanwhile: resync from scratch.
    if (isCurrent() && results.some((r) => r.status === "rejected")) await reloadAll();
  }, [refreshChannels]);

  /** Run the pending refresh soon: bursts merge into one, and never two at a time. */
  const scheduleFlush = useCallback(
    (delay: number) => {
      if (flushTimerRef.current || flushingRef.current) return;
      flushTimerRef.current = setTimeout(() => {
        flushingRef.current = true;
        const wasFull = pendingScopeRef.current.all;
        let wait = 300;
        flushUpdates()
          .then(() => {
            flushFailuresRef.current = 0;
            // A full reload follows missed events, which may include messages in the open chat.
            if (wasFull) setChatSignal((n) => n + 1);
          })
          .catch((err: { status?: number }) => {
            if (err.status === 401 || err.status === 403) return;
            // Connection trouble: keep trying, or the screen would stay out of date.
            pendingScopeRef.current.all = true;
            flushFailuresRef.current += 1;
            wait = Math.min(30000, 1000 * 2 ** flushFailuresRef.current);
          })
          .finally(() => {
            flushingRef.current = false;
            if (!scopeIsEmpty(pendingScopeRef.current)) scheduleFlush(wait);
          });
      }, delay);
    },
    [flushUpdates]
  );
  useEffect(
    () => () => {
      if (flushTimerRef.current) clearTimeout(flushTimerRef.current);
      flushTimerRef.current = null;
    },
    []
  );
  const hasConnectedRef = useRef(false);

  // Opening a node loads only that node; the workspace itself is already up to date.
  const bootstrapLoaded = bootstrap !== null;
  useEffect(() => {
    if (!bootstrapLoaded) return;
    if (!selectedNodeId) {
      setNodeDetail(null);
      return;
    }
    let cancelled = false;
    api
      .getWorkNodeDetail(actorOverrideRef.current, selectedNodeId)
      .then((detail) => {
        if (!cancelled) setNodeDetail(detail);
      })
      .catch(() => {
        if (!cancelled)
          refreshAllRef
            .current(actorOverrideRef.current, selectedNodeId)
            .catch(() => {});
      });
    return () => {
      cancelled = true;
    };
  }, [selectedNodeId, bootstrapLoaded]);

  useEffect(() => {
    if (!authChecked || !authenticated || inviteToken) return;
    refreshAllRef.current(actorOverride, selectedNodeIdRef.current).catch((err) => {
      const status = (err as { status?: number })?.status;
      if (status === 401) {
        handleSignOut();
        return;
      }
      showToast(err instanceof Error ? err.message : "Failed to load workspace");
    });
  }, [
    authChecked,
    authenticated,
    inviteToken,
    actorOverride,
    showToast,
    handleSignOut,
  ]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setQueryOpen((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  useEffect(() => {
    try {
      const stored = window.localStorage.getItem("decisioncontext-theme");
      if (stored === "dark" || stored === "light") setTheme(stored);
    } catch {
      /* storage unavailable; keep default */
    }
  }, []);

  useEffect(() => {
    try {
      window.localStorage.setItem("decisioncontext-theme", theme);
    } catch {
      /* ignore */
    }
    const root = document.documentElement;
    if (theme === "dark") {
      root.classList.add("dark");
    } else {
      root.classList.remove("dark");
    }
  }, [theme]);

  const realtimeActorId =
    authenticated && !inviteToken
      ? actorOverride || bootstrap?.current_actor.id || ""
      : "";
  const { connected: wsConnected, sendJson: sendWsJson } = useRealtime(
    realtimeActorId,
    (ev) => {
      if (ev.type === "connected" && Array.isArray(ev.online_actor_ids)) {
        setOnlineIds(ev.online_actor_ids);
        if (hasConnectedRef.current) {
          // Events were missed while disconnected. Spread the reloads out: after a server
          // restart every browser reconnects at once.
          pendingScopeRef.current.all = true;
          scheduleFlush(Math.random() * 3000);
        }
        hasConnectedRef.current = true;
        return;
      }
      if (ev.type === "presence.update" && ev.payload) {
        const aid = String(ev.payload.actor_id || "");
        const st = String(ev.payload.status || "");
        if (aid) {
          setOnlineIds((prev) =>
            st === "online"
              ? Array.from(new Set([...prev, aid]))
              : prev.filter((id) => id !== aid)
          );
        }
        return;
      }
      if (ev.type === "chat.typing" && ev.payload) {
        const cid = String(ev.payload.channel_id || "");
        const aid = String(ev.payload.actor_id || "");
        const typing = Boolean(ev.payload.is_typing);
        if (cid && aid) {
          setTypingByChannel((prev) => {
            const next = { ...(prev[cid] || {}) };
            if (typing) {
              next[aid] = Date.now() + 4500;
            } else {
              delete next[aid];
            }
            return { ...prev, [cid]: next };
          });
        }
        return;
      }
      if (ev.type === "live_room.started" && ev.payload) {
        const roomId = String(ev.payload.room_id || "");
        const startedBy = String(ev.payload.started_by || "");
        if (roomId && startedBy && startedBy !== realtimeActorId && joinedRoomIdRef.current !== roomId) {
          setIncomingCall({
            roomId,
            title: String(ev.payload.title || "Live call"),
            startedBy,
            chatChannelId: (ev.payload.chat_channel_id as string | null) || null,
            meetingId: (ev.payload.meeting_id as string | null) || null,
            workNodeId: (ev.payload.work_node_id as string | null) || null,
          });
          startRing();
        }
      }
      if (ev.type === "live_room.ended" && ev.payload) {
        const roomId = String(ev.payload.room_id || "");
        setIncomingCall((c) => {
          if (c?.roomId === roomId) {
            stopRing();
            return null;
          }
          return c;
        });
      }
      if (
        ev.type === "chat.message" &&
        ev.payload?.author_id &&
        ev.payload.author_id !== realtimeActorId
      ) {
        playMessageSound();
      }
      if (ev.type.startsWith("chat.") && ev.type !== "chat.read") {
        setChatSignal((n) => n + 1);
      }
      if (
        ev.type === "stream.agents_completed" &&
        ev.payload?.triggered_by === realtimeActorId
      ) {
        const n = Number(ev.payload.proposed_mutations || 0);
        if (n > 0) showToast(`AI suggested ${count(n, "change")}`);
      }
      if (
        ev.type === "stream.agents_failed" &&
        ev.payload?.triggered_by === realtimeActorId
      ) {
        showToast("Agents couldn't process that message");
      }
      addEventToScope(pendingScopeRef.current, ev, realtimeActorId);
      if (!scopeIsEmpty(pendingScopeRef.current)) {
        scheduleFlush(150 + Math.random() * 350);
      }
    },
    actorOverride
  );

  const handleAuthenticated = (_session: AuthSession) => {
    setAuthenticated(true);
    setActorOverride(null);
    setInviteToken(null);
    setResetToken(null);
    setSelectedNodeId(null);
    setActiveView("focus");
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      if (url.searchParams.has("invite") || url.searchParams.has("reset")) {
        url.searchParams.delete("invite");
        url.searchParams.delete("reset");
        window.history.replaceState({}, "", url.pathname + url.search);
      }
    }
  };

  const handleSelectNode = (nodeId: string) => {
    setSelectedNodeId(nodeId);
    setActiveView("node");
  };

  const handleOpenLiveRoom = async () => {
    const targetId = selectedNodeId || bootstrap?.work_nodes[0]?.id;
    if (!targetId) {
      showToast("Create a project first, then start a call");
      return;
    }
    const room = await api.startOrJoinLiveRoom(actorOverride, targetId);
    enterRoom(room);
    await refreshAll(actorOverride, selectedNodeId);
  };

  // Hooks stay above the early returns below.
  const people = bootstrap?.participants;
  const { stories, explanations } = useMemo(() => {
    const list = nodeDetail && people ? buildStories(nodeDetail, people) : [];
    return {
      stories: list,
      explanations: nodeDetail && people ? explainPending(nodeDetail, list, people) : new Map(),
    };
  }, [nodeDetail, people]);

  if (!authChecked) {
    return (
      <div className="flex h-screen items-center justify-center bg-surface-0 text-xs text-zinc-500">
        {serverAway ? "The server is not responding. Trying again..." : "Verifying session..."}
      </div>
    );
  }

  if (!authenticated || inviteToken || resetToken) {
    return (
      <AuthScreen
        inviteToken={inviteToken}
        resetToken={resetToken}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  if (!bootstrap) {
    return (
      <div className="flex h-screen items-center justify-center bg-surface-0 text-xs text-zinc-500">
        Loading DecisionContext Workspace...
      </div>
    );
  }

  const currentNodeSummary =
    bootstrap.work_nodes.find((n) => n.id === selectedNodeId) || null;
  const activeRoomNodeTitle =
    bootstrap.work_nodes.find((n) => n.id === activeRoom?.work_node_id)
      ?.title ||
    (activeRoom?.chat_channel_id
      ? "Channel call"
      : activeRoom?.meeting_id
      ? "Scheduled meeting"
      : "project");
  const openTasksCount = workspaceTasks.filter(
    (t) => t.status !== "done" && t.status !== "rejected"
  ).length;
  const chatUnreadCount = channels.reduce(
    (sum, c) => sum + (c.unread_count || 0),
    0
  );
  const upcomingMeetingsCount = meetings.filter(
    (m) => !isMeetingOver(m)
  ).length;
  const liveMeetingsCount = meetings.filter((m) => m.status === "live").length;

  return (
    <div className="flex h-dvh w-screen overflow-hidden bg-surface-0 text-zinc-900 dark:text-zinc-100">
      <Sidebar
        workspaceName={bootstrap.workspace.name}
        activeView={activeView}
        selectedNodeId={selectedNodeId}
        workNodes={bootstrap.work_nodes}
        participants={bootstrap.participants}
        mcpTools={mcpTools}
        settings={settings}
        focusCount={focusItems.length}
        chatUnreadCount={chatUnreadCount}
        meetingsCount={upcomingMeetingsCount}
        liveMeetingsCount={liveMeetingsCount}
        tasksCount={openTasksCount}
        wsConnected={wsConnected}
        open={navOpen}
        onClose={closeNav}
        onSelectFocus={() => setActiveView("focus")}
        onSelectChat={() => setActiveView("chat")}
        onSelectMeetings={() => setActiveView("meetings")}
        onSelectTasks={() => setActiveView("tasks")}
        onSelectNode={handleSelectNode}
        onSelectGraph={() => setActiveView("graph")}
        onOpenBridge={() => setBridgeOpen(true)}
        unmatchedEmails={unmatchedEmails}
        onOpenCreateNode={() => setCreateNodeOpen(true)}
        onOpenSettings={() => {
          setSettingsInitialTab("ai");
          setSettingsOpen(true);
        }}
      />

      {/* Main Floating Sheet Workspace */}
      <div className="flex flex-1 flex-col min-w-0 sm:my-2 sm:mr-2 sm:ml-2 lg:ml-0 sm:rounded-lg sm:border border-zinc-200 dark:border-white/[0.07] bg-surface-1 shadow-[0_1px_2px_rgba(19,22,21,0.05)] dark:shadow-none overflow-hidden">
        <TopBar
          onOpenNav={() => setNavOpen(true)}
          activeView={activeView}
          workspaceId={bootstrap.workspace.id}
          currentNode={currentNodeSummary}
          currentActor={bootstrap.current_actor}
          actorOverride={actorOverride}
          participants={bootstrap.participants}
          activeRoom={activeRoom}
          theme={theme}
          onToggleTheme={() =>
            setTheme((t) => (t === "dark" ? "light" : "dark"))
          }
          soundsOn={soundsOn}
          onToggleSounds={() => {
            const next = !soundsOn;
            setSoundsMuted(!next);
            setSoundsOn(next);
          }}
          onChangeActor={(nextId) => setActorOverride(nextId)}
          onOpenQuery={() => setQueryOpen(true)}
          onOpenConnectAgent={() => {
            setSettingsInitialTab("devices");
            setSettingsOpen(true);
          }}
          onLaunchOrToggleLiveRoom={handleOpenLiveRoom}
          onOpenSettings={() => {
            setSettingsInitialTab("ai");
            setSettingsOpen(true);
          }}
          onChangePassword={() => {
            setSettingsInitialTab("account");
            setSettingsOpen(true);
          }}
          onSignOut={handleSignOut}
        />

        <main className="flex-1 min-h-0 overflow-hidden">
          {activeView === "focus" && (
            <FocusFeedView
              items={focusItems}
              actor={bootstrap.current_actor}
              participants={bootstrap.participants}
              busyId={busyAction}
              emptyAction={
                bootstrap.participants.filter((p) => p.kind === "human").length === 1 && (
                  <div className="mt-6 w-full max-w-md space-y-2 text-left">
                    <h3 className="text-xs font-semibold text-zinc-700 dark:text-zinc-300">
                      Set up your workspace
                    </h3>
                    {(
                      [
                        ["Write down what you are working on", "Create a project. A few sentences are enough", () => setCreateNodeOpen(true)],
                        ["Invite a teammate", "They see the same document, tasks and decisions", () => {
                          setSettingsInitialTab("team");
                          setSettingsOpen(true);
                        }],
                        ["Connect your coding agent", "Claude Code, Codex, Antigravity, Cursor and others", () => {
                          setSettingsInitialTab("devices");
                          setSettingsOpen(true);
                        }],
                      ] as [string, string, () => void][]
                    ).map(([title, detail, onClick]) => (
                      <button
                        key={title}
                        type="button"
                        onClick={onClick}
                        className="block w-full rounded-lg border border-zinc-200 dark:border-white/[0.09] px-3.5 py-2.5 hover:bg-zinc-50 dark:hover:bg-white/[0.04]"
                      >
                        <span className="block text-left text-[13px] font-medium text-zinc-900 dark:text-zinc-100">
                          {title}
                        </span>
                        <span className="block text-left text-xs text-zinc-500">{detail}</span>
                      </button>
                    ))}
                  </div>
                )
              }
              onApproveMutation={async (mutId, note) => {
                setBusyAction(mutId);
                try {
                  await api.approveMutation(actorOverride, mutId, undefined, note);
                  showToast("Approved");
                  await refreshAll();
                } catch (err) {
                  // 409: the spec changed since this proposal and the edits overlap.
                  showToast(err instanceof Error ? err.message : "Approval failed");
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onRejectMutation={async (mutId, note, sendBack) => {
                setBusyAction(mutId);
                try {
                  showToast(await declineOrSendBack(mutId, note, sendBack));
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onApproveMany={async (picks) => {
                let done = 0;
                let problem = "";
                // One after the other: each builds on the document the one before it left.
                for (const { eventId, mutationIds, notes } of picks) {
                  try {
                    if (eventId) await api.approveAllForEvent(actorOverride, eventId, mutationIds, notes);
                    else for (const id of mutationIds) await api.approveMutation(actorOverride, id, undefined, notes[id]);
                    done += mutationIds.length;
                  } catch (err) {
                    problem = err instanceof Error ? err.message : "Some could not be approved";
                  }
                }
                showToast(problem ? `${done} approved. ${problem}` : `${done} approved`);
                await refreshAll();
              }}
              onApproveAllEvent={async (eventId, mutationIds, notes) => {
                setBusyAction(eventId);
                try {
                  await api.approveAllForEvent(actorOverride, eventId, mutationIds, notes);
                  showToast("All proposed updates approved");
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onApproveTaskGate={async (taskId, note) => {
                setBusyAction(taskId);
                try {
                  await api.approveTaskGate(actorOverride, taskId, note);
                  showToast("Approved. Work can start");
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onSteerEvent={async (eventId, instruction) => {
                setBusyAction(eventId);
                try {
                  await api.steerFocusEvent(actorOverride, eventId, instruction);
                  showToast("AI suggested it again with your changes");
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onEscalateEvent={async (eventId) => {
                setBusyAction(eventId);
                try {
                  const room = await api.escalateEventToLiveRoom(
                    actorOverride,
                    eventId
                  );
                  enterRoom(room);
                  setSelectedNodeId(room.work_node_id);
                  setActiveView("node");
                  showToast("Call started");
                  await refreshAll(actorOverride, room.work_node_id);
                } finally {
                  setBusyAction(null);
                }
              }}
              onResolveEvent={async (eventId) => {
                setBusyAction(eventId);
                try {
                  await api.resolveFocusEvent(actorOverride, eventId);
                  showToast("Marked item resolved");
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onSendOutboundReply={async (workNodeId, payload) => {
                await api.sendOutboundBridge(actorOverride, {
                  work_node_id: workNodeId,
                  ...payload,
                });
                showToast(`Reply dispatched to ${payload.external_to}`);
                await refreshAll();
              }}
              onOpenNode={handleSelectNode}
            />
          )}

          {activeView === "chat" && (
            <ChatView
              channels={channels}
              participants={bootstrap.participants}
              workNodes={bootstrap.work_nodes}
              currentActor={bootstrap.current_actor}
              actorOverride={actorOverride}
              onlineIds={onlineIds}
              typingByChannel={typingByChannel}
              selectedChannelId={selectedChannelId}
              chatSignal={chatSignal}
              onSelectChannel={setSelectedChannelId}
              onSendTyping={(channelId, isTyping) =>
                sendWsJson({
                  type: "chat.typing",
                  channel_id: channelId,
                  is_typing: isTyping,
                })
              }
              onChannelsChanged={refreshChannels}
              onStartHuddle={async (channelId) => {
                const room = await api.startChannelHuddle(
                  actorOverride,
                  channelId
                );
                enterRoom(room);
                showToast("Call started");
                await refreshAll();
              }}
              onScheduleMeetingFromChat={(ch) => {
                setMeetingDraftSeed({
                  title:
                    ch.kind === "dm"
                      ? `Sync: ${ch.name}`
                      : `#${ch.name} Sync`,
                  attendeeIds: ch.member_ids.filter(
                    (id) => id !== bootstrap.current_actor.id
                  ),
                  workNodeId: ch.linked_work_node_id || null,
                  chatChannelId: ch.id,
                });
                setActiveView("meetings");
              }}
              onPromoted={async (res) => {
                if (res.mode === "work_node" && res.work_node) {
                  showToast(`Promoted to WorkNode "${res.work_node.title}"`);
                } else if (res.task) {
                  showToast(`Promoted to Task "${res.task.title}"`);
                }
                await refreshAll();
              }}
              onOpenNode={handleSelectNode}
            />
          )}

          {activeView === "meetings" && (
            <MeetingsView
              meetings={meetings}
              participants={bootstrap.participants}
              workNodes={bootstrap.work_nodes}
              channels={channels}
              currentActor={bootstrap.current_actor}
              actorOverride={actorOverride}
              initialDraft={meetingDraftSeed}
              onClearInitialDraft={() => setMeetingDraftSeed(null)}
              onRefresh={async () => {
                await refreshAll();
              }}
              onJoinMeeting={async (meetingId) => {
                const room = await api.joinMeetingRoom(
                  actorOverride,
                  meetingId
                );
                enterRoom(room);
                showToast(`Joined live meeting: ${room.title}`);
                await refreshAll();
              }}
              onOpenNode={handleSelectNode}
              onToast={showToast}
            />
          )}

          {activeView === "tasks" && (
            <TasksView
              tasks={workspaceTasks}
              workNodes={bootstrap.work_nodes}
              participants={bootstrap.participants}
              currentActor={bootstrap.current_actor}
              onPatchTask={async (taskId, payload) => {
                await api.patchTask(actorOverride, taskId, payload);
                await refreshAll();
              }}
              onDeleteTask={async (taskId) => {
                await api.deleteTask(actorOverride, taskId);
                showToast("Task deleted");
                await refreshAll();
              }}
              onRunWithAi={async (taskId) => {
                const res = await api.runTaskWithAgent(actorOverride, taskId);
                showToast(
                  res.error
                    ? `AI task run notice: ${res.error}`
                    : "AI deliverable generated"
                );
                await refreshAll();
                return res.task;
              }}
              onOpenNode={handleSelectNode}
            />
          )}

          {activeView === "graph" && (
            <StateGraphView
              nodes={bootstrap.work_nodes}
              edges={bootstrap.edges}
              onSelectNode={handleSelectNode}
              onCreateEdge={async (sourceId, targetId, relationType) => {
                await api.createNodeEdge(
                  actorOverride,
                  sourceId,
                  targetId,
                  relationType
                );
                showToast("Link added");
                await refreshAll();
              }}
              onDeleteEdge={async (nodeId, edgeId) => {
                await api.deleteNodeEdge(actorOverride, nodeId, edgeId);
                showToast("Link removed");
                await refreshAll();
              }}
            />
          )}

          {activeView === "node" && nodeDetail && (
            <WorkNodeWorkspace
              key={nodeDetail.node.id}
              detail={nodeDetail}
              stories={stories}
              topSlot={
                <CatchUpPanel
                  explanations={explanations}
                  nodeId={nodeDetail.node.id}
                  actorOverride={actorOverride}
                  participants={bootstrap.participants}
                  busyAction={busyAction}
                  canClearGate={canClearGates(bootstrap.current_actor)}
                  pendingIds={
                    new Set([
                      ...nodeDetail.mutations
                        .filter((m) => m.approval_status === "pending_approval")
                        .map((m) => m.id),
                      ...nodeDetail.tasks
                        .filter((t) => t.status === "awaiting_approval")
                        .map((t) => t.id),
                    ])
                  }
                  onSeen={(seenId) =>
                    setBootstrap((prev) =>
                      prev
                        ? {
                            ...prev,
                            work_nodes: prev.work_nodes.map((n) =>
                              n.id === seenId ? { ...n, changes_since_view: 0 } : n
                            ),
                          }
                        : prev
                    )
                  }
                  onApproveMutation={async (mutId, note) => {
                    setBusyAction(mutId);
                    try {
                      await api.approveMutation(actorOverride, mutId, undefined, note);
                      showToast("Approved");
                    } catch (err) {
                      showToast(err instanceof Error ? err.message : "Approval failed");
                      throw err;
                    } finally {
                      setBusyAction(null);
                      await refreshAll();
                    }
                  }}
                  onRejectMutation={async (mutId, note, sendBack) => {
                    setBusyAction(mutId);
                    try {
                      showToast(await declineOrSendBack(mutId, note, sendBack));
                    } catch (err) {
                      showToast(err instanceof Error ? err.message : "Could not decline this");
                      throw err;
                    } finally {
                      setBusyAction(null);
                      await refreshAll();
                    }
                  }}
                  onApproveTaskGate={async (taskId, note) => {
                    setBusyAction(taskId);
                    try {
                      await api.approveTaskGate(actorOverride, taskId, note);
                      showToast("Approved. Work can start");
                    } catch (err) {
                      showToast(err instanceof Error ? err.message : "Approval failed");
                      throw err;
                    } finally {
                      setBusyAction(null);
                      await refreshAll();
                    }
                  }}
                />
              }
              participants={bootstrap.participants}
              allNodes={bootstrap.work_nodes}
              busyAction={busyAction}
              onPatchNode={async (payload) => {
                await api.patchWorkNode(
                  actorOverride,
                  nodeDetail.node.id,
                  payload
                );
                showToast("Saved");
                await refreshAll();
              }}
              onDraftSpec={async (brief) => {
                const res = await api.draftNodeSpec(
                  actorOverride,
                  nodeDetail.node.id,
                  brief
                );
                showToast(
                  res.used_openrouter
                    ? "AI drafted the document"
                    : "Added a draft to the document"
                );
                await refreshAll();
              }}
              onDeleteNode={async () => {
                const deletedId = nodeDetail.node.id;
                await api.deleteWorkNode(actorOverride, deletedId);
                setSelectedNodeId(null);
                setActiveView("focus");
                showToast("Project deleted");
                await refreshAll(actorOverride, null);
              }}
              onPostMessage={async (content) => {
                setBusyAction("stream");
                try {
                  const res = await api.postStreamMessage(
                    actorOverride,
                    nodeDetail.node.id,
                    content,
                    true
                  );
                  if (res.agents_status === "queued") {
                    showToast("AI is reading this…");
                  }
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onApproveMutation={async (mutId, editedAfterState, note) => {
                setBusyAction(mutId);
                try {
                  await api.approveMutation(
                    actorOverride,
                    mutId,
                    editedAfterState,
                    note
                  );
                  showToast("Approved");
                  await refreshAll();
                } catch (err) {
                  // 409: the spec changed since this proposal and the edits overlap.
                  showToast(err instanceof Error ? err.message : "Approval failed");
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onRejectMutation={async (mutId, note, sendBack) => {
                setBusyAction(mutId);
                try {
                  showToast(await declineOrSendBack(mutId, note, sendBack));
                  await refreshAll();
                } finally {
                  setBusyAction(null);
                }
              }}
              onRestoreMutation={async (mutId) => {
                await api.restoreSpecVersion(
                  actorOverride,
                  nodeDetail.node.id,
                  mutId
                );
                showToast("Went back to the earlier version");
                await refreshAll();
              }}
              onCreateTask={async (payload) => {
                await api.createTask(actorOverride, nodeDetail.node.id, payload);
                showToast("Task created");
                await refreshAll();
              }}
              onPatchTask={async (taskId, payload) => {
                await api.patchTask(actorOverride, taskId, payload);
                await refreshAll();
              }}
              onDeleteTask={async (taskId) => {
                await api.deleteTask(actorOverride, taskId);
                showToast("Task deleted");
                await refreshAll();
              }}
              onRunTaskWithAi={async (taskId) => {
                const res = await api.runTaskWithAgent(actorOverride, taskId);
                showToast(
                  res.error
                    ? `AI task run notice: ${res.error}`
                    : "AI deliverable generated"
                );
                await refreshAll();
                return res.task;
              }}
              onUploadAttachment={async (file) => {
                await api.uploadAttachment(
                  actorOverride,
                  nodeDetail.node.id,
                  file
                );
                showToast(`Attached ${file.name}`);
                await refreshAll();
              }}
              onDeleteAttachment={async (attachmentId) => {
                await api.deleteAttachment(actorOverride, attachmentId);
                showToast("Attachment deleted");
                await refreshAll();
              }}
              onDownloadAttachment={async (attachment) => {
                await api.downloadAttachment(
                  actorOverride,
                  attachment.id,
                  attachment.filename
                );
              }}
              onSendOutboundReply={async (payload) => {
                await api.sendOutboundBridge(actorOverride, {
                  work_node_id: nodeDetail.node.id,
                  ...payload,
                });
                showToast(`Reply dispatched to ${payload.external_to}`);
                await refreshAll();
              }}
              onCreateEdge={async (targetId, relationType) => {
                await api.createNodeEdge(
                  actorOverride,
                  nodeDetail.node.id,
                  targetId,
                  relationType
                );
                showToast("Link added");
                await refreshAll();
              }}
              onDeleteEdge={async (edgeId) => {
                await api.deleteNodeEdge(
                  actorOverride,
                  nodeDetail.node.id,
                  edgeId
                );
                showToast("Link removed");
                await refreshAll();
              }}
              onOpenNode={handleSelectNode}
            />
          )}
        </main>
      </div>

      {activeRoom && activeRoom.status === "active" && (
        <LiveRoomOverlay
          room={activeRoom}
          nodeTitle={activeRoomNodeTitle}
          participants={bootstrap.participants}
          currentActor={bootstrap.current_actor}
          actorOverride={actorOverride}
          onSendTranscript={async (roomId, text) => {
            try {
              const res = await api.postLiveRoomTranscript(
                actorOverride,
                roomId,
                text
              );
              setActiveRoom(res.room);
              if (res.added_canvas_notes.length > 0) {
                showToast("Captured on the room canvas");
              }
              if (res.agent_reply_status === "queued") {
                showToast("Room Agent is answering…");
              }
            } catch (err) {
              showToast(
                err instanceof Error ? err.message : "Transcript update failed"
              );
            }
          }}
          onInviteParticipant={async (roomId, participantId) => {
            const updated = await api.addLiveRoomParticipant(
              actorOverride,
              roomId,
              participantId
            );
            setActiveRoom(updated);
            showToast("Added to the call");
          }}
          onCanvasAction={async (roomId, payload) => {
            const updated = await api.updateLiveRoomCanvas(
              actorOverride,
              roomId,
              payload
            );
            setActiveRoom(updated);
          }}
          onEndRoom={async (roomId) => {
            await api.endLiveRoom(actorOverride, roomId);
            leaveRoom();
            showToast("Call ended. The summary and suggested changes appear in the project shortly");
            await refreshAll();
          }}
          onSummarize={async (roomId) => {
            try {
              const res = await api.summarizeLiveRoom(actorOverride, roomId);
              setActiveRoom(res.room);
              showToast(res.reused ? "Nothing new since the last summary" : "Summary added to the transcript");
            } catch (err) {
              showToast(err instanceof Error ? err.message : "Summary failed");
            }
          }}
          onOpenNode={handleSelectNode}
          onLeave={() => {
            leaveRoom();
            showToast("You left the call");
          }}
        />
      )}

      {incomingCall && (
        <div
          role="alertdialog"
          aria-label="Incoming call"
          className="fixed top-4 right-4 z-50 w-[min(360px,calc(100vw-2rem))] rounded-xl border border-emerald-500/40 bg-surface-1 p-3.5 shadow-2xl"
        >
          <div className="flex items-center gap-2.5">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-emerald-500/15 text-lg animate-pulse">
              📞
            </span>
            <div className="min-w-0 flex-1">
              <p className="truncate text-xs font-semibold text-zinc-950 dark:text-zinc-100">
                {bootstrap.participants.find((p) => p.id === incomingCall.startedBy)?.name || "Someone"} started a call
              </p>
              <p className="truncate text-[11px] text-zinc-500">{incomingCall.title}</p>
            </div>
          </div>
          <div className="mt-3 flex justify-end gap-2">
            <button
              onClick={() => {
                stopRing();
                setIncomingCall(null);
              }}
              className="rounded-lg px-3 py-1.5 text-xs font-medium text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-white/[0.06]"
            >
              Dismiss
            </button>
            <button
              onClick={async () => {
                const call = incomingCall;
                stopRing();
                setIncomingCall(null);
                try {
                  const room = call.chatChannelId
                    ? await api.startChannelHuddle(actorOverride, call.chatChannelId)
                    : call.meetingId
                      ? await api.joinMeetingRoom(actorOverride, call.meetingId)
                      : call.workNodeId
                        ? await api.startOrJoinLiveRoom(actorOverride, call.workNodeId)
                        : null;
                  if (room) enterRoom(room);
                } catch (err) {
                  showToast(err instanceof Error ? err.message : "Couldn't join the call");
                }
              }}
              className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
            >
              Join
            </button>
          </div>
        </div>
      )}

      <ExternalBridgeDrawer
        open={bridgeOpen}
        onClose={() => setBridgeOpen(false)}
        actorOverride={actorOverride}
        workNodes={bootstrap.work_nodes}
        onRouted={async () => {
          await refreshAll();
        }}
        onJumpToNode={handleSelectNode}
      />

      <CommandPaletteModal
        open={queryOpen}
        onClose={() => setQueryOpen(false)}
        actor={bootstrap.current_actor}
        actorOverride={actorOverride}
        workNodes={bootstrap.work_nodes}
        onJumpToNode={handleSelectNode}
        onSelectView={setActiveView}
        onOpenBridge={() => setBridgeOpen(true)}
        onOpenSettings={() => {
          setSettingsInitialTab("ai");
          setSettingsOpen(true);
        }}
        onOpenCreateNode={() => setCreateNodeOpen(true)}
        onStartLiveRoom={() => {
          handleOpenLiveRoom().catch((err) =>
            showToast(
              err instanceof Error ? err.message : "Could not start the call"
            )
          );
        }}
      />

      <CreateNodeModal
        open={createNodeOpen}
        onClose={() => setCreateNodeOpen(false)}
        existingNodes={bootstrap.work_nodes}
        onCreate={async (payload: {
          title: string;
          node_type: NodeType;
          parent_id: string | null;
          priority: Priority;
          living_spec: string;
          access_policy: { min_clearance: number; required_scopes: string[] };
        }) => {
          const created = await api.createWorkNode(actorOverride, payload);
          setSelectedNodeId(created.id);
          setActiveView("node");
          showToast(`Created "${created.title}"`);
          await refreshAll(actorOverride, created.id);
        }}
      />

      <SettingsModal
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        initialTab={settingsInitialTab}
        actorOverride={actorOverride}
        currentActor={bootstrap.current_actor}
        participants={bootstrap.participants}
        mcpTools={mcpTools}
        onChanged={async (msg) => {
          showToast(msg);
          await refreshAll();
        }}
      />

      {toast && (
        <div className="fixed bottom-5 left-1/2 -translate-x-1/2 z-50 rounded-full border border-zinc-200/80 dark:border-white/[0.12] bg-zinc-900/92 dark:bg-zinc-800 backdrop-blur-xl px-4 py-2 text-xs font-medium text-white shadow-2xl">
          {toast}
        </div>
      )}
    </div>
  );
}
