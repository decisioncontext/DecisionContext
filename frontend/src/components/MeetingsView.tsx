"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Pencil,
  AlertTriangle,
  ArrowUpRight,
  Calendar,
  CalendarPlus,
  Clock,
  Download,
  List,
  Radio,
  Repeat,
  Sparkles,
  Trash2,
  Users,
  Video,
} from "lucide-react";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";
import type {
  AvailabilitySlot,
  ChatChannel,
  MeetingRecurrence,
  Participant,
  ScheduledMeeting,
  WorkNodeSummary,
} from "@/lib/types";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Modal } from "@/components/ui/modal";
import { PeopleSearchNote, SearchField, usePeopleSearch } from "@/components/ui/people-search";
import { ParticipantAvatar } from "@/components/ui/avatar";

export interface MeetingDraftSeed {
  title?: string;
  attendeeIds?: string[];
  workNodeId?: string | null;
  chatChannelId?: string | null;
}

const pad = (n: number) => String(n).padStart(2, "0");

/** Everything on this screen is in the viewer's own timezone; only the API speaks UTC. */
const localDate = (d: Date) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const localTime = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const localZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

/** The next full or half hour, so a new meeting never starts in the past. */
function nextHalfHour(): Date {
  const half = 30 * 60_000;
  return new Date(Math.ceil((Date.now() + 1) / half) * half);
}

function formatSlotTime(iso: string): string {
  return localTime(new Date(iso));
}

function formatMeetingRange(startsIso: string, endsIso: string): string {
  const s = new Date(startsIso);
  const e = new Date(endsIso);
  const datePart = s.toLocaleDateString(undefined, {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
  const t1 = s.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const t2 = e.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return `${datePart} · ${t1} – ${t2}`;
}

const splitEmails = (raw: string) => raw.split(/[,;\s]+/).filter(Boolean);

/** A one-time meeting that nobody started is over once its time has passed. */
export function isMeetingOver(m: ScheduledMeeting): boolean {
  if (m.status === "live") return false;
  return (
    m.status === "completed" || m.status === "cancelled" || Date.parse(m.next_ends_at) < Date.now()
  );
}

export function MeetingsView({
  meetings,
  participants,
  workNodes,
  channels,
  currentActor,
  actorOverride,
  initialDraft = null,
  onClearInitialDraft,
  onRefresh,
  onJoinMeeting,
  onOpenNode,
  onToast,
}: {
  meetings: ScheduledMeeting[];
  participants: Participant[];
  workNodes: WorkNodeSummary[];
  channels: ChatChannel[];
  currentActor: Participant;
  actorOverride: string | null;
  initialDraft?: MeetingDraftSeed | null;
  onClearInitialDraft?: () => void;
  onRefresh: () => Promise<void>;
  onJoinMeeting: (meetingId: string) => Promise<void>;
  onOpenNode: (nodeId: string) => void;
  onToast: (msg: string) => void;
}) {
  const [viewMode, setViewMode] = useState<"agenda" | "week">("agenda");
  const [filterNodeId, setFilterNodeId] = useState<string>("");
  const [showPast, setShowPast] = useState(false);

  const [createOpen, setCreateOpen] = useState(false);
  const [editing, setEditing] = useState<ScheduledMeeting | null>(null);
  const [title, setTitle] = useState("");
  const [dateStr, setDateStr] = useState(() => localDate(nextHalfHour()));
  const [timeStr, setTimeStr] = useState(() => localTime(nextHalfHour()));
  const [durationMins, setDurationMins] = useState(30);
  const [recurrence, setRecurrence] = useState<MeetingRecurrence>("none");
  const [attendeeIds, setAttendeeIds] = useState<string[]>([]);
  const teammates = useMemo(
    () => participants.filter((p) => p.id !== currentActor.id && p.is_active),
    [participants, currentActor.id]
  );
  const attendeeSearch = usePeopleSearch(teammates, attendeeIds);
  const [workNodeId, setWorkNodeId] = useState<string>("");
  const [chatChannelId, setChatChannelId] = useState<string>("");
  const [externalEmails, setExternalEmails] = useState("");
  const [agenda, setAgenda] = useState("");
  const [sendInvites, setSendInvites] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  const [checkingSlots, setCheckingSlots] = useState(false);
  const [freeSlots, setFreeSlots] = useState<AvailabilitySlot[] | null>(null);
  const [weekOffset, setWeekOffset] = useState(0);

  const participantMap = useMemo(
    () => new Map(participants.map((p) => [p.id, p])),
    [participants]
  );

  useEffect(() => {
    if (!initialDraft) return;
    const next = nextHalfHour();
    setDateStr(localDate(next));
    setTimeStr(localTime(next));
    setTitle(initialDraft.title || "");
    setAttendeeIds(initialDraft.attendeeIds || []);
    setWorkNodeId(initialDraft.workNodeId || "");
    setChatChannelId(initialDraft.chatChannelId || "");
    setFreeSlots(null);
    setCreateOpen(true);
    onClearInitialDraft?.();
  }, [initialDraft, onClearInitialDraft]);

  const nodeMeetings = useMemo(
    () => meetings.filter((m) => !filterNodeId || m.work_node_id === filterNodeId),
    [filterNodeId, meetings]
  );
  const filteredMeetings = useMemo(
    () =>
      nodeMeetings
        .filter((m) => showPast || !isMeetingOver(m))
        .sort((a, b) => a.next_starts_at.localeCompare(b.next_starts_at)),
    [nodeMeetings, showPast]
  );

  const liveMeetings = filteredMeetings.filter((m) => m.status === "live");

  const weekDays = useMemo(() => {
    const base = new Date();
    base.setHours(0, 0, 0, 0);
    const day = base.getDay();
    const diffToMon = (day === 0 ? -6 : 1 - day) + weekOffset * 7;
    base.setDate(base.getDate() + diffToMon);
    return Array.from({ length: 7 }, (_, i) => {
      const d = new Date(base);
      d.setDate(base.getDate() + i);
      return d;
    });
  }, [weekOffset]);

  const handleFindSlots = async () => {
    setCheckingSlots(true);
    try {
      const targetIds = Array.from(
        new Set([currentActor.id, ...attendeeIds])
      );
      const avail = await api.getMeetingAvailability(
        actorOverride,
        targetIds,
        dateStr,
        durationMins
      );
      setFreeSlots(avail.free_slots);
    } catch (err) {
      onToast(
        err instanceof Error ? err.message : "Failed checking availability"
      );
    } finally {
      setCheckingSlots(false);
    }
  };

  const closeForm = () => {
    setCreateOpen(false);
    setEditing(null);
    setTitle("");
    setAgenda("");
    setAttendeeIds([]);
    setExternalEmails("");
    setRecurrence("none");
    setWorkNodeId("");
    setChatChannelId("");
    setFreeSlots(null);
  };

  const openEdit = (m: ScheduledMeeting) => {
    const starts = new Date(m.next_starts_at);
    setEditing(m);
    setTitle(m.title);
    setAgenda(m.agenda);
    setDateStr(localDate(starts));
    setTimeStr(localTime(starts));
    setDurationMins(Math.round((Date.parse(m.next_ends_at) - starts.getTime()) / 60_000));
    setRecurrence(m.recurrence_rule as MeetingRecurrence);
    setAttendeeIds(m.attendees.map((a) => a.participant_id).filter((id) => id !== m.organizer_id));
    setWorkNodeId(m.work_node_id || "");
    setExternalEmails(m.external_emails.join(", "));
    setFreeSlots(null);
    setCreateOpen(true);
  };

  const handleCreateMeeting = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || submitting) return;
    setSubmitting(true);
    try {
      const starts = new Date(`${dateStr}T${timeStr}:00`);
      const ends = new Date(starts.getTime() + durationMins * 60_000);
      if (editing) {
        const moved =
          starts.getTime() !== Date.parse(editing.next_starts_at) ||
          ends.getTime() !== Date.parse(editing.next_ends_at);
        await api.updateMeeting(actorOverride, editing.id, {
          title: title.trim(),
          agenda: agenda.trim(),
          // Unchanged times are left out: a series would otherwise lose its earlier dates.
          ...(moved && {
            starts_at: starts.toISOString(),
            ends_at: ends.toISOString(),
            timezone: localZone(),
          }),
          recurrence_rule: recurrence,
          work_node_id: workNodeId || "",
          attendee_ids: attendeeIds,
          external_emails: splitEmails(externalEmails),
        });
        closeForm();
        onToast(editing.invites_sent ? "Meeting updated and attendees emailed" : "Meeting updated");
        await onRefresh();
        return;
      }
      await api.createMeeting(actorOverride, {
        title: title.trim(),
        agenda: agenda.trim(),
        starts_at: starts.toISOString(),
        ends_at: ends.toISOString(),
        timezone: localZone(),
        recurrence_rule: recurrence,
        work_node_id: workNodeId || null,
        chat_channel_id: chatChannelId || null,
        attendee_ids: attendeeIds,
        external_emails: splitEmails(externalEmails),
        auto_record_summary: true,
        send_invites: sendInvites,
      });
      closeForm();
      onToast("Meeting scheduled");
      await onRefresh();
    } catch (err) {
      onToast(
        err instanceof Error ? err.message : "Failed saving the meeting"
      );
    } finally {
      setSubmitting(false);
    }
  };

  const handleRsvp = async (
    meetingId: string,
    rsvp: "accepted" | "tentative" | "declined"
  ) => {
    try {
      await api.rsvpMeeting(actorOverride, meetingId, rsvp);
      await onRefresh();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Failed updating RSVP");
    }
  };

  const handleDelete = async (m: ScheduledMeeting) => {
    const what = m.recurrence_rule === "none" ? "" : " and all its repeats";
    const told = m.invites_sent && !isMeetingOver(m) ? " Attendees will get a cancellation email." : "";
    if (!window.confirm(`Delete "${m.title}"${what} for everyone?${told}`)) return;
    try {
      await api.deleteMeeting(actorOverride, m.id);
      onToast("Meeting cancelled & removed");
      await onRefresh();
    } catch (err) {
      onToast(err instanceof Error ? err.message : "Unable to delete meeting");
    }
  };

  const isAdmin =
    currentActor.kind === "human" &&
    (currentActor.role === "admin" ||
      currentActor.role === "owner" ||
      currentActor.clearance_level >= 4);

  return (
    <div className="flex h-full flex-col overflow-hidden">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-zinc-200/70 dark:border-white/[0.06] px-4 sm:px-6 py-3.5">
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50 dark:bg-white/[0.03] p-0.5">
            <button
              type="button"
              onClick={() => setViewMode("agenda")}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium",
                viewMode === "agenda"
                  ? "bg-white dark:bg-zinc-800 text-zinc-950 dark:text-white shadow-xs"
                  : "text-zinc-500"
              )}
            >
              <List className="h-3.5 w-3.5" /> Agenda
            </button>
            <button
              type="button"
              onClick={() => setViewMode("week")}
              className={cn(
                "inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium",
                viewMode === "week"
                  ? "bg-white dark:bg-zinc-800 text-zinc-950 dark:text-white shadow-xs"
                  : "text-zinc-500"
              )}
            >
              <Calendar className="h-3.5 w-3.5" /> Week Grid
            </button>
          </div>

          <select
            value={filterNodeId}
            onChange={(e) => setFilterNodeId(e.target.value)}
            className="w-full min-w-0 sm:w-auto sm:max-w-xs h-8 rounded-xl border border-zinc-200/80 dark:border-white/[0.08] bg-white dark:bg-zinc-900 px-2.5 text-xs outline-hidden"
          >
            <option value="">All meetings</option>
            {workNodes.map((n) => (
              <option key={n.id} value={n.id}>
                {n.title}
              </option>
            ))}
          </select>

          <label className="inline-flex items-center gap-1.5 text-xs text-zinc-500 cursor-pointer ml-1">
            <input
              type="checkbox"
              checked={showPast}
              onChange={(e) => setShowPast(e.target.checked)}
              className="accent-indigo-500"
            />
            Show past
          </label>
        </div>

        <Button
          type="button"
          variant="primary"
          onClick={() => {
            const next = nextHalfHour();
            setDateStr(localDate(next));
            setTimeStr(localTime(next));
            setFreeSlots(null);
            setCreateOpen(true);
          }}
        >
          <CalendarPlus className="h-3.5 w-3.5" />
          Schedule Meeting
        </Button>
      </div>

      {/* Live Now Strip */}
      {liveMeetings.length > 0 && (
        <div className="mx-6 mt-4 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-emerald-500/30 bg-emerald-500/[0.08] px-4 py-2.5">
          <div className="flex items-center gap-2 text-xs text-emerald-800 dark:text-emerald-200">
            <Radio className="h-4 w-4 text-emerald-500 animate-pulse" />
            <span className="font-semibold">Live Now:</span>
            <span>{liveMeetings[0].title}</span>
          </div>
          <Button
            type="button"
            size="xs"
            variant="emerald"
            onClick={() => void onJoinMeeting(liveMeetings[0].id)}
          >
            <Video className="h-3.5 w-3.5" />
            Join the call
          </Button>
        </div>
      )}

      {/* Body */}
      <div className="flex-1 overflow-y-auto px-4 sm:px-6 py-4">
        {viewMode === "agenda" ? (
          filteredMeetings.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-zinc-200 dark:border-white/[0.1] p-10 text-center">
              <Calendar className="mx-auto h-7 w-7 text-zinc-400" />
              <p className="mt-2 text-sm font-medium text-zinc-800 dark:text-zinc-200">
                No scheduled meetings yet
              </p>
              <p className="mt-1 text-xs text-zinc-500">
                Plan one here. What you decide in a meeting is saved to its project.
              </p>
            </div>
          ) : (
            <div className="space-y-3 max-w-4xl">
              {filteredMeetings.map((mtg) => {
                const myRsvp =
                  mtg.attendees.find((a) => a.participant_id === currentActor.id)
                    ?.rsvp || "pending";
                const canDelete =
                  mtg.organizer_id === currentActor.id || isAdmin;
                return (
                  <div
                    key={mtg.id}
                    className="rounded-2xl border border-zinc-200/80 dark:border-white/[0.08] bg-white/70 dark:bg-white/[0.02] p-4 transition-all"
                  >
                    <div className="flex flex-col md:flex-row md:items-start justify-between gap-3">
                      <div className="min-w-0 space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          <h3 className="text-sm font-semibold text-zinc-950 dark:text-zinc-100">
                            {mtg.title}
                          </h3>
                          {mtg.status === "live" && (
                            <Badge tone="emerald">
                              <Radio className="h-2.5 w-2.5" /> Live
                            </Badge>
                          )}
                          {mtg.status === "completed" && (
                            <Badge tone="neutral">Completed</Badge>
                          )}
                          {mtg.recurrence_rule !== "none" && (
                            <Badge tone="indigo">
                              <Repeat className="h-2.5 w-2.5" />{" "}
                              {mtg.recurrence_rule}
                            </Badge>
                          )}
                          {mtg.has_conflict && (
                            <Badge tone="amber">
                              <AlertTriangle className="h-2.5 w-2.5" /> Conflict
                            </Badge>
                          )}
                          {mtg.work_node_id && mtg.work_node_title && (
                            <button
                              type="button"
                              onClick={() =>
                                mtg.work_node_id && onOpenNode(mtg.work_node_id)
                              }
                              className="inline-flex items-center gap-1 rounded-full border border-indigo-500/25 bg-indigo-500/10 px-2 py-0.5 text-[10.5px] font-medium text-indigo-600 dark:text-indigo-300"
                            >
                              <ArrowUpRight className="h-3 w-3" />
                              {mtg.work_node_title}
                            </button>
                          )}
                        </div>

                        <div className="flex items-center gap-2 text-xs text-zinc-500">
                          <Clock className="h-3.5 w-3.5" />
                          <span>
                            {formatMeetingRange(mtg.next_starts_at, mtg.next_ends_at)}
                          </span>
                          <span className="font-mono text-[10.5px]">
                            ({localZone()})
                          </span>
                        </div>

                        {mtg.agenda && (
                          <p className="text-xs text-zinc-600 dark:text-zinc-300 whitespace-pre-wrap">
                            {mtg.agenda}
                          </p>
                        )}

                        <div className="flex flex-wrap items-center gap-2 pt-1">
                          {mtg.attendees.map((att) => {
                            const p = participantMap.get(att.participant_id);
                            return (
                              <span
                                key={att.participant_id}
                                className="inline-flex items-center gap-1.5 rounded-full border border-zinc-200/80 dark:border-white/[0.08] px-2 py-0.5 text-[11px]"
                              >
                                <ParticipantAvatar participant={p} size="xs" />
                                <span className="text-zinc-800 dark:text-zinc-200">
                                  {p?.name || att.participant_id}
                                </span>
                                <span
                                  className={cn(
                                    "text-[10px] font-medium",
                                    att.rsvp === "accepted"
                                      ? "text-emerald-500"
                                      : att.rsvp === "declined"
                                      ? "text-rose-500"
                                      : att.rsvp === "tentative"
                                      ? "text-amber-500"
                                      : "text-zinc-400"
                                  )}
                                >
                                  {att.rsvp}
                                </span>
                              </span>
                            );
                          })}
                        </div>
                      </div>

                      <div className="flex flex-col items-start md:items-end gap-2 shrink-0">
                        <div className="inline-flex rounded-lg border border-zinc-200 dark:border-white/[0.09] p-0.5 text-[11px]">
                          {(
                            [
                              ["accepted", "Accept"],
                              ["tentative", "Maybe"],
                              ["declined", "Decline"],
                            ] as const
                          ).map(([val, lbl]) => (
                            <button
                              key={val}
                              type="button"
                              onClick={() => void handleRsvp(mtg.id, val)}
                              className={cn(
                                "rounded-md px-2 py-0.5 font-medium transition-colors",
                                myRsvp === val
                                  ? val === "accepted"
                                    ? "bg-emerald-700 text-white"
                                    : val === "declined"
                                    ? "bg-rose-600 text-white"
                                    : "bg-amber-700 text-white"
                                  : "text-zinc-500 hover:text-zinc-900 dark:hover:text-zinc-100"
                              )}
                            >
                              {lbl}
                            </button>
                          ))}
                        </div>

                        <div className="flex items-center gap-1.5">
                          {mtg.status !== "cancelled" && (
                            <Button
                              type="button"
                              size="xs"
                              variant={mtg.status === "live" ? "emerald" : "primary"}
                              onClick={() => void onJoinMeeting(mtg.id)}
                            >
                              <Video className="h-3.5 w-3.5" />
                              {mtg.live_room_id ? "Join the call" : "Start Room"}
                            </Button>
                          )}
                          <Button
                            type="button"
                            size="xs"
                            variant="secondary"
                            onClick={() =>
                              void api
                                .downloadMeetingIcs(
                                  actorOverride,
                                  mtg.id,
                                  mtg.title
                                )
                                .catch((e) =>
                                  onToast(
                                    e instanceof Error ? e.message : "Export failed"
                                  )
                                )
                            }
                            title="Add to your calendar"
                          >
                            <Download className="h-3.5 w-3.5" /> .ics
                          </Button>
                          {canDelete && (
                            <Button
                              type="button"
                              size="xs"
                              variant="secondary"
                              onClick={() => openEdit(mtg)}
                              title="Edit or reschedule"
                              aria-label={`Edit ${mtg.title}`}
                            >
                              <Pencil className="h-3.5 w-3.5" />
                            </Button>
                          )}
                          {canDelete && (
                            <Button
                              type="button"
                              size="xs"
                              variant="danger"
                              onClick={() => void handleDelete(mtg)}
                              title="Cancel & Delete Meeting"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </Button>
                          )}
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )
        ) : (
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <div className="text-xs font-medium text-zinc-500">
                Week of {localDate(weekDays[0])} ({localZone()})
              </div>
              <div className="flex items-center gap-1.5">
                <Button
                  type="button"
                  size="xs"
                  variant="secondary"
                  onClick={() => setWeekOffset((w) => w - 1)}
                >
                  Prev
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant="secondary"
                  onClick={() => setWeekOffset(0)}
                >
                  Today
                </Button>
                <Button
                  type="button"
                  size="xs"
                  variant="secondary"
                  onClick={() => setWeekOffset((w) => w + 1)}
                >
                  Next
                </Button>
              </div>
            </div>
            <div className="grid grid-cols-1 md:grid-cols-7 gap-2.5">
              {weekDays.map((dayDate) => {
                const dayIso = localDate(dayDate);
                const dayMeetings = nodeMeetings
                  .filter((m) => m.status !== "cancelled")
                  .flatMap((m) =>
                    // Dates outside the period the server sends still show a one-time meeting.
                    (m.recurrence_rule === "none" ? [m] : m.occurrences)
                      .filter((o) => localDate(new Date(o.starts_at)) === dayIso)
                      .map((o) => ({ m, at: o.starts_at, ends: o.ends_at }))
                  )
                  .sort((a, b) => a.at.localeCompare(b.at));
                return (
                  <div
                    key={dayIso}
                    className="min-h-[260px] rounded-2xl border border-zinc-200/80 dark:border-white/[0.08] bg-zinc-50/40 dark:bg-white/[0.02] p-2.5 flex flex-col gap-2"
                  >
                    <div className="flex items-center justify-between border-b border-zinc-200/60 dark:border-white/[0.06] pb-1.5 text-[11px] font-semibold">
                      <span>
                        {dayDate.toLocaleDateString(undefined, {
                          weekday: "short",
                        })}
                      </span>
                      <span className="font-mono text-zinc-400">
                        {dayIso.slice(5)}
                      </span>
                    </div>
                    {dayMeetings.length === 0 ? (
                      <span className="text-[11px] text-zinc-400">No events</span>
                    ) : (
                      dayMeetings.map(({ m, at, ends }) => (
                        <div
                          key={m.id + at}
                          className={cn(
                            "rounded-xl border p-2 text-[11px] space-y-1",
                            m.has_conflict
                              ? "border-amber-500/40 bg-amber-500/10"
                              : "border-indigo-500/25 bg-indigo-500/[0.08]"
                          )}
                        >
                          <div className="font-semibold text-zinc-900 dark:text-zinc-100 truncate">
                            {m.title}
                          </div>
                          <div className="font-mono text-[10px] text-zinc-500">
                            {formatSlotTime(at)}
                          </div>
                          {at === m.next_starts_at && !isMeetingOver(m) && Date.parse(ends) > Date.now() && (
                            <button
                              type="button"
                              onClick={() => void onJoinMeeting(m.id)}
                              className="inline-flex items-center gap-1 text-[10.5px] font-medium text-indigo-600 dark:text-indigo-300 hover:underline"
                            >
                              <Video className="h-3 w-3" /> Join Room
                            </button>
                          )}
                        </div>
                      ))
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* Schedule Meeting Modal */}
      <Modal
        open={createOpen}
        onClose={closeForm}
        title={editing ? "Edit Meeting" : "Schedule Meeting"}
        subtitle={
          !editing
            ? "Pick a time that suits everyone. Link a project to keep its decisions there."
            : editing.recurrence_rule === "none"
              ? "A new time asks everyone to reply again."
              : "Changes apply to this and all later dates. A new time asks everyone to reply again."
        }
      >
        <form onSubmit={handleCreateMeeting} className="space-y-3 text-xs">
          <div>
            <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
              Meeting Title
            </label>
            <input
              required
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Architecture Review / Weekly Sync"
              className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
            />
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            <div>
              <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                Date
              </label>
              <input
                type="date"
                required
                value={dateStr}
                onChange={(e) => {
                  setDateStr(e.target.value);
                  setFreeSlots(null);
                }}
                className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-2.5 py-1.5 text-xs outline-hidden"
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                Start time ({localZone()})
              </label>
              <input
                type="time"
                required
                value={timeStr}
                onChange={(e) => setTimeStr(e.target.value)}
                className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-2.5 py-1.5 text-xs outline-hidden"
              />
            </div>
            <div>
              <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                Duration
              </label>
              <select
                value={durationMins}
                onChange={(e) => {
                  setDurationMins(Number(e.target.value));
                  setFreeSlots(null);
                }}
                className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-2.5 py-1.5 text-xs outline-hidden"
              >
                <option value={15}>15 min</option>
                <option value={30}>30 min</option>
                <option value={45}>45 min</option>
                <option value={60}>60 min</option>
                <option value={90}>90 min</option>
                {![15, 30, 45, 60, 90].includes(durationMins) && (
                  <option value={durationMins}>{durationMins} min</option>
                )}
              </select>
            </div>
            <div>
              <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                Recurrence
              </label>
              <select
                value={recurrence}
                onChange={(e) =>
                  setRecurrence(e.target.value as MeetingRecurrence)
                }
                className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-2.5 py-1.5 text-xs outline-hidden"
              >
                <option value="none">One-time</option>
                <option value="daily">Daily</option>
                <option value="weekdays">Weekdays</option>
                <option value="weekly">Weekly</option>
                <option value="biweekly">Biweekly</option>
                <option value="monthly">Monthly</option>
              </select>
            </div>
          </div>

          <div>
            <div className="mb-1 flex items-center justify-between">
              <label className="font-medium text-zinc-600 dark:text-zinc-300">
                Attendees
              </label>
              <button
                type="button"
                onClick={() => void handleFindSlots()}
                disabled={checkingSlots}
                className="inline-flex items-center gap-1 text-[11px] font-medium text-indigo-600 dark:text-indigo-300 hover:underline"
              >
                <Sparkles className="h-3 w-3" />
                {checkingSlots ? "Checking..." : "Find Free Slots"}
              </button>
            </div>
            <SearchField
              value={attendeeSearch.query}
              onChange={attendeeSearch.setQuery}
              placeholder="Find people by name or handle"
              className="mb-2"
            />
            <div className="flex flex-wrap gap-1.5 max-h-28 overflow-y-auto">
              {attendeeSearch.visible
                .map((p) => {
                  const selected = attendeeIds.includes(p.id);
                  return (
                    <button
                      key={p.id}
                      type="button"
                      onClick={() => {
                        setFreeSlots(null);
                        setAttendeeIds((prev) =>
                          prev.includes(p.id)
                            ? prev.filter((id) => id !== p.id)
                            : [...prev, p.id]
                        );
                      }}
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
              <PeopleSearchNote shown={attendeeSearch.visible.length} hiddenCount={attendeeSearch.hiddenCount} />
            </div>
            {freeSlots && (
              <div className="mt-2 rounded-xl border border-emerald-500/25 bg-emerald-500/[0.06] p-2.5">
                <div className="mb-1.5 text-[10.5px] font-semibold text-emerald-700 dark:text-emerald-300">
                  Available slots ({durationMins}m):
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {freeSlots.length === 0 ? (
                    <span className="text-[11px] text-zinc-500">
                      No open slots between 09:00 and 18:00.
                    </span>
                  ) : (
                    freeSlots.slice(0, 10).map((slot) => {
                      const hhmm = localTime(new Date(slot.starts_at));
                      return (
                        <button
                          key={slot.starts_at}
                          type="button"
                          onClick={() => setTimeStr(hhmm)}
                          className={cn(
                            "rounded-full border px-2 py-0.5 font-mono text-[10.5px]",
                            timeStr === hhmm
                              ? "border-emerald-500 bg-emerald-700 text-white"
                              : "border-emerald-500/30 bg-white dark:bg-zinc-900 text-emerald-700 dark:text-emerald-300"
                          )}
                        >
                          {hhmm}
                        </button>
                      );
                    })
                  )}
                </div>
              </div>
            )}
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            <div>
              <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                Project (optional)
              </label>
              <select
                value={workNodeId}
                onChange={(e) => setWorkNodeId(e.target.value)}
                className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs outline-hidden"
              >
                <option value="">Not part of a project</option>
                {workNodes.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.title}
                  </option>
                ))}
              </select>
            </div>
            {!editing && (
            <div>
              <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
                Post Announcement in Chat
              </label>
              <select
                value={chatChannelId}
                onChange={(e) => setChatChannelId(e.target.value)}
                className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs outline-hidden"
              >
                <option value="">None</option>
                {channels.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.kind === "dm" ? c.name : `#${c.name}`}
                  </option>
                ))}
              </select>
            </div>
            )}
          </div>

          <div>
            <label className="mb-1 block font-medium text-zinc-600 dark:text-zinc-300">
              Agenda / Prep Notes
            </label>
            <textarea
              rows={2}
              value={agenda}
              onChange={(e) => setAgenda(e.target.value)}
              placeholder="Key decisions & review goals..."
              className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-2 text-xs outline-hidden"
            />
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 items-center">
            <input
              value={externalEmails}
              onChange={(e) => setExternalEmails(e.target.value)}
              placeholder="External guests (comma-separated emails)"
              className="w-full rounded-xl border border-zinc-200 dark:border-white/[0.1] bg-white dark:bg-zinc-900 px-3 py-1.5 text-xs outline-hidden"
            />
            {!editing && (
            <label className="inline-flex items-center gap-2 text-[11px] text-zinc-500 cursor-pointer">
              <input
                type="checkbox"
                checked={sendInvites}
                onChange={(e) => setSendInvites(e.target.checked)}
                className="accent-indigo-500"
              />
              Email .ics calendar invites (requires workspace SMTP)
            </label>
            )}
          </div>

          <div className="flex justify-end gap-2 pt-2">
            <Button
              type="button"
              variant="ghost"
              onClick={closeForm}
            >
              Cancel
            </Button>
            <Button type="submit" variant="primary" disabled={submitting}>
              {submitting ? "Saving..." : editing ? "Save Changes" : "Schedule Meeting"}
            </Button>
          </div>
        </form>
      </Modal>
    </div>
  );
}
