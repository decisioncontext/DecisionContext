"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { cn } from "@/lib/utils";

/** [emoji, search keywords] grouped by category. Curated to stay dependency-free. */
const CATEGORIES: { label: string; icon: string; items: [string, string][] }[] = [
  {
    label: "Smileys",
    icon: "😀",
    items: [
      ["😀", "grin smile happy"], ["😃", "smile happy"], ["😄", "smile laugh"], ["😁", "grin beam"],
      ["😆", "laugh lol"], ["😅", "sweat laugh nervous"], ["🤣", "rofl rolling laugh"], ["😂", "joy tears laugh lol"],
      ["🙂", "slight smile"], ["🙃", "upside down"], ["😉", "wink"], ["😊", "blush smile"],
      ["😇", "innocent halo"], ["🥰", "love hearts"], ["😍", "heart eyes love"], ["🤩", "star struck wow"],
      ["😘", "kiss"], ["😋", "yum tasty"], ["😛", "tongue"], ["😜", "wink tongue crazy"],
      ["🤪", "zany crazy"], ["🤗", "hug"], ["🤭", "oops giggle"], ["🤫", "shush quiet"],
      ["🤔", "thinking hmm"], ["🤐", "zipper mouth"], ["🤨", "raised eyebrow skeptical"], ["😐", "neutral"],
      ["😑", "expressionless"], ["😶", "no mouth speechless"], ["😏", "smirk"], ["😒", "unamused"],
      ["🙄", "eye roll"], ["😬", "grimace awkward"], ["😌", "relieved"], ["😔", "pensive sad"],
      ["😪", "sleepy"], ["😴", "sleeping zzz"], ["😷", "mask sick"], ["🤒", "thermometer sick"],
      ["🤯", "mind blown exploding"], ["🥳", "party celebrate"], ["😎", "cool sunglasses"], ["🤓", "nerd"],
      ["🧐", "monocle inspect"], ["😕", "confused"], ["😟", "worried"], ["😮", "open mouth wow"],
      ["😲", "astonished shocked"], ["🥺", "pleading puppy"], ["😢", "cry sad tear"], ["😭", "sob crying"],
      ["😱", "scream fear"], ["😤", "triumph huff"], ["😡", "angry mad"], ["🤬", "cursing swear"],
      ["💀", "skull dead"], ["💩", "poop"], ["🤡", "clown"], ["👻", "ghost"],
      ["🤖", "robot bot agent"], ["😺", "cat smile"],
    ],
  },
  {
    label: "Gestures",
    icon: "👍",
    items: [
      ["👍", "thumbs up yes +1 like"], ["👎", "thumbs down no -1"], ["👏", "clap applause"], ["🙌", "raised hands hooray"],
      ["👋", "wave hello bye"], ["🤝", "handshake deal"], ["🙏", "pray please thanks"], ["✋", "raised hand stop"],
      ["🤚", "back hand"], ["🖐️", "hand fingers"], ["👌", "ok perfect"], ["🤌", "pinched fingers"],
      ["✌️", "victory peace"], ["🤞", "fingers crossed luck"], ["🤟", "love you"], ["🤘", "rock on"],
      ["🤙", "call me shaka"], ["👈", "point left"], ["👉", "point right"], ["👆", "point up"],
      ["👇", "point down"], ["☝️", "index up"], ["✊", "fist"], ["👊", "punch fist bump"],
      ["💪", "muscle strong flex"], ["🫡", "salute"], ["🫶", "heart hands"], ["👀", "eyes look watching"],
      ["🧠", "brain smart"], ["🗣️", "speaking"],
    ],
  },
  {
    label: "Hearts",
    icon: "❤️",
    items: [
      ["❤️", "heart love red"], ["🧡", "orange heart"], ["💛", "yellow heart"], ["💚", "green heart"],
      ["💙", "blue heart"], ["💜", "purple heart"], ["🖤", "black heart"], ["🤍", "white heart"],
      ["💔", "broken heart"], ["❣️", "heart exclamation"], ["💕", "two hearts"], ["💖", "sparkling heart"],
      ["💯", "100 hundred perfect"], ["💥", "boom collision"], ["💫", "dizzy"], ["💬", "speech bubble comment"],
    ],
  },
  {
    label: "Work",
    icon: "🚀",
    items: [
      ["🚀", "rocket ship launch"], ["🔥", "fire lit hot"], ["✅", "check done yes"], ["☑️", "check box"],
      ["✔️", "check mark"], ["❌", "x no cross"], ["⚠️", "warning caution"], ["🚧", "construction wip"],
      ["🐛", "bug"], ["🛠️", "tools fix"], ["⚙️", "gear settings"], ["🔧", "wrench"],
      ["📌", "pin"], ["📎", "paperclip attach"], ["📝", "memo note write"], ["📋", "clipboard"],
      ["📅", "calendar date"], ["⏰", "alarm clock"], ["⏳", "hourglass waiting"], ["📈", "chart up growth"],
      ["📉", "chart down"], ["📊", "bar chart"], ["💡", "idea light bulb"], ["🎯", "target goal"],
      ["🏁", "finish flag"], ["🔒", "lock secure"], ["🔑", "key"], ["📣", "megaphone announce"],
      ["🔔", "bell notify"], ["💻", "laptop computer"], ["🖥️", "desktop"], ["📱", "phone mobile"],
      ["☕", "coffee"], ["🍕", "pizza"], ["🏆", "trophy win"], ["🥇", "gold medal first"],
      ["🎉", "tada party celebrate"], ["🎊", "confetti"], ["✨", "sparkles"], ["⭐", "star"],
      ["🌟", "glowing star"], ["⚡", "zap lightning fast"], ["🧵", "thread"], ["🤷", "shrug"],
    ],
  },
];

export const QUICK_REACTIONS = ["👍", "❤️", "😂", "🎉", "🔥", "👀", "✅", "🙏"];

export function EmojiPicker({
  onSelect,
  onClose,
  className,
}: {
  onSelect: (emoji: string) => void;
  onClose: () => void;
  className?: string;
}) {
  const [query, setQuery] = useState("");
  const [tab, setTab] = useState(0);
  const rootRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    searchRef.current?.focus();
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) onClose();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [onClose]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return CATEGORIES[tab].items;
    return CATEGORIES.flatMap((c) => c.items).filter(([, kw]) => kw.includes(q));
  }, [query, tab]);

  return (
    <div
      ref={rootRef}
      role="dialog"
      aria-label="Emoji picker"
      className={cn(
        "z-50 w-72 rounded-xl border border-zinc-200/80 dark:border-white/[0.1] bg-surface-1 p-2 shadow-2xl",
        className
      )}
    >
      <input
        ref={searchRef}
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === "Enter" && visible[0]) {
            e.preventDefault();
            onSelect(visible[0][0]);
          }
        }}
        placeholder="Search emoji…"
        className="mb-2 w-full rounded-lg border border-zinc-200/80 dark:border-white/[0.08] bg-transparent px-2.5 py-1.5 text-xs text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:border-brand-500/50 focus:outline-hidden"
      />
      {!query && (
        <div className="mb-1.5 flex gap-1 border-b border-zinc-200/70 dark:border-white/[0.07] pb-1.5">
          {CATEGORIES.map((c, i) => (
            <button
              key={c.label}
              type="button"
              title={c.label}
              onClick={() => setTab(i)}
              className={cn(
                "rounded-md px-2 py-1 text-base transition-colors",
                i === tab ? "bg-brand-500/15" : "hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06]"
              )}
            >
              {c.icon}
            </button>
          ))}
        </div>
      )}
      <div className="grid max-h-52 grid-cols-8 gap-0.5 overflow-y-auto">
        {visible.map(([emoji, kw]) => (
          <button
            key={emoji + kw}
            type="button"
            title={kw.split(" ")[0]}
            onClick={() => onSelect(emoji)}
            className="rounded-md p-1 text-lg leading-none transition-transform hover:scale-125 hover:bg-zinc-900/[0.05] dark:hover:bg-white/[0.06]"
          >
            {emoji}
          </button>
        ))}
        {visible.length === 0 && (
          <p className="col-span-8 py-4 text-center text-[11px] text-zinc-500">No emoji match “{query}”</p>
        )}
      </div>
    </div>
  );
}
