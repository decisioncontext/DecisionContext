import { Bot } from "lucide-react";
import { cn, initialsFor } from "@/lib/utils";
import type { Participant } from "@/lib/types";

export function ParticipantAvatar({
  participant,
  size = "sm",
}: {
  participant?: Participant | null;
  size?: "xs" | "sm" | "md";
}) {
  const sizes = {
    xs: "w-5 h-5 text-[9px]",
    sm: "w-6 h-6 text-[10px]",
    md: "w-8 h-8 text-xs",
  };
  const isAgent = participant?.kind === "agent";
  const color = participant?.avatar_color || "#106C61";

  return (
    <div
      className={cn(
        "relative inline-flex shrink-0 items-center justify-center font-semibold text-white ",
        isAgent ? "rounded-[5px]" : "rounded-full",
        sizes[size]
      )}
      style={{
        // Darkened so white initials are readable on the lighter colors.
        background: `color-mix(in srgb, ${color} 78%, black)`,
      }}
      title={participant ? `${participant.name}, ${participant.title}` : "System"}
    >
      {isAgent ? (
        <Bot className={size === "xs" ? "w-2.5 h-2.5" : "w-3.5 h-3.5"} />
      ) : (
        <span>{initialsFor(participant?.name || "1C")}</span>
      )}
    </div>
  );
}
