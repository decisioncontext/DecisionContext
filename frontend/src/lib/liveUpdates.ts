import type { FocusFeedItem } from "./types";
import type { RealtimeMessage } from "./useRealtime";

/** What a batch of realtime events requires the app to refetch. */
export interface RefreshScope {
  all: boolean;
  nodeIds: Set<string>;
  channels: boolean;
  meetings: boolean;
  room: boolean;
}

export const emptyScope = (): RefreshScope => ({
  all: false,
  nodeIds: new Set(),
  channels: false,
  meetings: false,
  room: false,
});

/** Above this many changed nodes, one workspace load is cheaper than one request per node. */
export const MAX_NODES_PER_REFRESH = 8;

/**
 * Add to `scope` only what `ev` can have changed, so one person's edit does not make
 * every open browser reload the whole workspace. Unknown events fall back to a full reload.
 */
export function addEventToScope(
  scope: RefreshScope,
  ev: RealtimeMessage,
  selfId: string
): void {
  const payload = ev.payload || {};
  const nodeId = payload.work_node_id ? String(payload.work_node_id) : null;
  const [family] = ev.type.split(".");

  if (ev.type === "work_node.created" || ev.type === "work_node.deleted") {
    scope.all = true;
  } else if (ev.type === "chat.read") {
    // Everyone reading a channel sends one of these; only our own changes our unread counts.
    if (payload.actor_id === selfId) scope.channels = true;
  } else if (family === "chat") {
    scope.channels = true;
  } else if (ev.type === "live_room.transcript" || ev.type === "live_room.canvas_updated") {
    scope.room = true;
  } else if (family === "live_room") {
    scope.room = true;
    if (nodeId) scope.nodeIds.add(nodeId);
    if (payload.chat_channel_id) scope.channels = true;
    if (payload.meeting_id) scope.meetings = true;
  } else if (family === "meeting") {
    scope.meetings = true;
  } else if (nodeId) {
    scope.nodeIds.add(nodeId);
  } else {
    scope.all = true;
  }
}

export function scopeIsEmpty(s: RefreshScope): boolean {
  return !s.all && s.nodeIds.size === 0 && !s.channels && !s.meetings && !s.room;
}

const URGENCY_RANK: Record<string, number> = { critical: 0, high: 1, normal: 2, low: 3 };

/** Same order as `build_focus_items` on the server: most urgent first, then newest. */
export function compareFocusItems(a: FocusFeedItem, b: FocusFeedItem): number {
  const rank = (i: FocusFeedItem) => URGENCY_RANK[i.urgency] ?? 2;
  return rank(a) - rank(b) || Date.parse(b.created_at) - Date.parse(a.created_at);
}
