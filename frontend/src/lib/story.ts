/**
 * Turns a project's records into short stories: what someone said, what was decided because of
 * it, and what happened next. Built only from what the server already let this person load.
 */
import type {
  ExecutionTask,
  Participant,
  StateMutationLog,
  StreamEvent,
  WorkNodeDetail,
} from "./types";
import { plainText } from "./utils";

export type StepTone = "waiting" | "done" | "moving" | "stopped";

export interface StoryStep {
  id: string;
  kind: "document" | "task";
  /** What the step is about, e.g. the change or the task. */
  title: string;
  /** Where it stands, in words: "Approved by Maya". */
  status: string;
  tone: StepTone;
  /** What the reviewer added, or why they declined. */
  note?: string | null;
  at: string;
}

export interface Story {
  id: string;
  kind: "message" | "email" | "meeting" | "session" | "edit";
  /** "Maya said", "legal@acme.io wrote", "In a meeting". */
  lead: string;
  /** What was said. Null when the cause was not recorded. */
  quote: string | null;
  /** The event to jump to in the conversation. */
  eventId: string | null;
  who: Participant | null;
  at: string;
  steps: StoryStep[];
  /** Someone still has to decide something. */
  waiting: boolean;
}

const TASK_WORDS: Record<ExecutionTask["status"], [string, StepTone]> = {
  proposed: ["Suggested, waiting for approval", "waiting"],
  awaiting_approval: ["Waiting for approval", "waiting"],
  todo: ["Not started", "moving"],
  in_progress: ["In progress", "moving"],
  blocked: ["Blocked", "stopped"],
  done: ["Done", "done"],
  rejected: ["Declined", "stopped"],
};

export function taskStatusWords(status: ExecutionTask["status"]): string {
  return TASK_WORDS[status]?.[0] ?? status;
}

const firstName = (p: Participant | undefined) => p?.name.split(/\s+/)[0];

/** Agents write "Add task: [HIGH RISK] …" titles for the review list; the story needs only the subject. */
const subject = (title: string) =>
  title.replace(/^(Add task|Propose task):\s*/i, "").replace(/^\[HIGH RISK\]\s*/i, "");

/** The reviewer's own words. The server fills in a standard text when they gave none. */
const reviewerNote = (m: StateMutationLog | undefined): string | null =>
  m?.review_note && !/^(Rejected by reviewer$|Superseded by )/.test(m.review_note) ? m.review_note : null;

export function buildStories(
  detail: Pick<WorkNodeDetail, "stream_events" | "mutations" | "tasks">,
  participants: Participant[]
): Story[] {
  const people = new Map(participants.map((p) => [p.id, p]));
  const events = new Map(detail.stream_events.map((e) => [e.id, e]));
  const mutations = new Map(detail.mutations.map((m) => [m.id, m]));
  const tasks = new Map(detail.tasks.map((t) => [t.id, t]));

  /** Follow replies and proposals back to the message, email or meeting that started them. */
  const rootOf = (eventId: string): string => {
    const seen = new Set<string>();
    let id = eventId;
    for (;;) {
      seen.add(id);
      const parent = events.get(id)?.parent_event_id;
      if (!parent || seen.has(parent) || !events.has(parent)) return id;
      id = parent;
    }
  };

  const causeOfMutation = (m: StateMutationLog): string | null =>
    m.source_event_id
      ? `event:${rootOf(m.source_event_id)}`
      : m.source_live_room_id
      ? `room:${m.source_live_room_id}`
      : null;

  const causeOfTask = (t: ExecutionTask): string | null => {
    if (t.source_event_id) return `event:${rootOf(t.source_event_id)}`;
    const m = t.source_mutation_id ? mutations.get(t.source_mutation_id) : undefined;
    return m ? causeOfMutation(m) : null;
  };

  const steps = new Map<string, StoryStep[]>();
  const add = (cause: string, step: StoryStep) => {
    const list = steps.get(cause);
    if (list) list.push(step);
    else steps.set(cause, [step]);
  };

  for (const m of detail.mutations) {
    // Task records are told through the task itself, which knows where it stands now.
    if (m.target_type === "execution_task" && tasks.has(m.target_id)) continue;
    if (m.target_type !== "living_spec" && m.target_type !== "execution_task") continue;
    const cause = causeOfMutation(m);
    // A removed task with no known cause tells the reader nothing.
    if (!cause && m.target_type === "execution_task") continue;
    const reviewer = firstName(people.get(m.reviewed_by_id ?? ""));
    const version = Number(m.after_state?.spec_version) || null;
    const [status, tone]: [string, StepTone] =
      m.approval_status === "pending_approval"
        ? ["Waiting for approval", "waiting"]
        : m.approval_status === "rejected" && m.review_note?.startsWith("Superseded by ")
        ? ["Replaced by a newer suggestion", "stopped"]
        : m.approval_status === "rejected"
        ? [`${detail.tasks.some((t) => t.source_mutation_id === m.id && t.id !== m.target_id) ? "Sent back" : "Declined"}${reviewer ? ` by ${reviewer}` : ""}`, "stopped"]
        : m.approval_status === "approved"
        ? [
            `${reviewer ? `Approved by ${reviewer}` : "Approved"}${version ? `, now version ${version}` : ""}`,
            "done",
          ]
        : [version ? `Saved as version ${version}` : "Saved", "done"];
    add(cause ?? `edit:${m.id}`, {
      id: m.id,
      kind: m.target_type === "living_spec" ? "document" : "task",
      title: subject(m.title),
      status,
      tone,
      note: reviewerNote(m),
      at: m.reviewed_at ?? m.created_at,
    });
  }

  const declinedBy = new Map(
    detail.mutations
      .filter((m) => m.target_type === "execution_task" && m.approval_status === "rejected")
      .map((m) => [m.target_id, m.reviewed_by_id])
  );
  const taskNotes = new Map<string, string>();
  for (const m of detail.mutations) {
    const note = m.target_type === "execution_task" ? reviewerNote(m) : null;
    if (note && !taskNotes.has(m.target_id)) taskNotes.set(m.target_id, note);
  }
  for (const t of detail.tasks) {
    const cause = causeOfTask(t);
    if (!cause) continue;
    const [words, tone] = TASK_WORDS[t.status] ?? [t.status, "moving"];
    const assignee = firstName(people.get(t.assignee_id ?? ""));
    const decliner = firstName(people.get(declinedBy.get(t.id) ?? ""));
    add(cause, {
      id: t.id,
      kind: "task",
      title: t.title,
      status:
        t.status === "rejected"
          ? decliner
            ? `Declined by ${decliner}`
            : words
          : assignee
          ? `${words} · ${assignee}`
          : words,
      tone,
      note: taskNotes.get(t.id),
      at: t.updated_at,
    });
  }

  const stories: Story[] = [];
  for (const [cause, list] of steps) {
    list.sort((a, b) => a.kind.localeCompare(b.kind) || a.at.localeCompare(b.at));
    const at = list.reduce((max, s) => (s.at > max ? s.at : max), list[0].at);
    const [type, id] = [cause.slice(0, cause.indexOf(":")), cause.slice(cause.indexOf(":") + 1)];
    const base = { id: cause, at, steps: list, waiting: list.some((s) => s.tone === "waiting") };
    if (type === "event") {
      stories.push({ ...base, ...describeEvent(events.get(id), people) });
    } else if (type === "room") {
      stories.push({ ...base, kind: "meeting", lead: "In a meeting", quote: null, eventId: null, who: null });
    } else {
      const who = people.get(mutations.get(id)?.actor_id ?? "") ?? null;
      stories.push({
        ...base,
        kind: "edit",
        lead: `${firstName(who ?? undefined) ?? "Someone"} changed the document`,
        quote: null,
        eventId: null,
        who,
      });
    }
  }

  return stories.sort(
    (a, b) => Number(b.waiting) - Number(a.waiting) || b.at.localeCompare(a.at)
  );
}

function describeEvent(
  ev: StreamEvent | undefined,
  people: Map<string, Participant>
): Pick<Story, "kind" | "lead" | "quote" | "eventId" | "who"> {
  if (!ev) {
    return { kind: "message", lead: "From an earlier message", quote: null, eventId: null, who: null };
  }
  const who = people.get(ev.author_id ?? "") ?? null;
  if (ev.event_type === "external_email_in" || ev.event_type === "external_email_out") {
    const from = String(ev.metadata_json?.external_from || "Someone outside");
    return {
      kind: "email",
      lead: ev.event_type === "external_email_in" ? `${from} wrote` : `${firstName(who ?? undefined) ?? "We"} wrote`,
      quote: plainText(String(ev.metadata_json?.subject || ev.summary || ev.content)),
      eventId: ev.id,
      who: null,
    };
  }
  const capture = ev.metadata_json?.capture as { with?: string | null } | undefined;
  if (capture) {
    // The decisions themselves follow as steps, so there is nothing to quote.
    const lead = capture.with ? `${capture.with.split(/\s+/)[0]} decided while coding with AI` : "Decided while coding with AI";
    return { kind: "session", lead, quote: null, eventId: ev.id, who };
  }
  if (ev.event_type === "live_room_summary") {
    return { kind: "meeting", lead: "In a meeting", quote: plainText(ev.summary || ev.content), eventId: ev.id, who: null };
  }
  const name = firstName(who ?? undefined) ?? "Someone";
  return {
    kind: "message",
    lead: who?.kind === "agent" ? `${name} (AI) reported` : `${name} said`,
    quote: plainText(ev.content),
    eventId: ev.id,
    who,
  };
}

/** What happens once a suggested change is approved. */
export function afterApproval(
  target: "document" | "task",
  task: ExecutionTask | null | undefined,
  assignee: Participant | undefined
): string {
  if (target === "document") return "The project document is updated for everyone who can see it.";
  const who = assignee ? ` for ${assignee.name}` : "";
  return task?.approval_required
    ? `The task is added${who}. It is high risk, so it needs one more approval before work starts.`
    : `The task is added${who} and work can start.`;
}

/** What happens once a high-risk task is approved. */
export function afterGateApproval(assignee: Participant | undefined): string {
  return assignee
    ? `The task moves to In progress and ${assignee.name} can start.`
    : "The task moves to In progress. Nobody is assigned to it yet.";
}

export interface Explanation {
  why: string | null;
  then: string;
}

/** For everything still waiting on this project: what led to it and what approving does. */
export function explainPending(
  detail: Pick<WorkNodeDetail, "stream_events" | "mutations" | "tasks">,
  stories: Story[],
  participants: Participant[]
): Map<string, Explanation> {
  const people = new Map(participants.map((p) => [p.id, p]));
  const tasks = new Map(detail.tasks.map((t) => [t.id, t]));
  const why = new Map<string, string>();
  for (const s of stories) {
    if (s.kind === "session") {
      // Each decision came with its own reason.
      for (const m of detail.mutations) {
        if (s.steps.some((step) => step.id === m.id)) why.set(m.id, `${s.lead}. ${m.rationale}`);
      }
      continue;
    }
    if (!s.quote) continue;
    for (const step of s.steps) why.set(step.id, `${s.lead}: “${s.quote}”`);
  }
  const out = new Map<string, Explanation>();
  for (const m of detail.mutations) {
    if (m.approval_status !== "pending_approval") continue;
    const task = m.target_type === "execution_task" ? tasks.get(m.target_id) : undefined;
    out.set(m.id, {
      why: why.get(m.id) ?? why.get(m.target_id) ?? null,
      then: afterApproval(
        m.target_type === "execution_task" ? "task" : "document",
        task,
        people.get(task?.assignee_id ?? "")
      ),
    });
  }
  for (const t of detail.tasks) {
    if (t.status !== "awaiting_approval") continue;
    out.set(t.id, { why: why.get(t.id) ?? null, then: afterGateApproval(people.get(t.assignee_id ?? "")) });
  }
  return out;
}
