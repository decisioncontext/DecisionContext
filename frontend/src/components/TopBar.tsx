"use client";

import { useEffect, useRef, useState } from "react";
import {
  Bot,
  Check,
  ChevronDown,
  Command,
  KeyRound,
  LogOut,
  Menu,
  Bell,
  BellOff,
  Moon,
  Radio,
  Search,
  Settings,
  Shield,
  Sun,
  Video,
} from "lucide-react";
import { clearanceLabel, cn } from "@/lib/utils";
import type { LiveRoomSession, Participant, WorkNodeSummary } from "@/lib/types";
import { Button } from "@/components/ui/button";
import { ParticipantAvatar } from "@/components/ui/avatar";

export function TopBar({
  onOpenNav,
  activeView,
  workspaceId,
  currentNode,
  currentActor,
  actorOverride,
  participants,
  activeRoom,
  theme,
  onToggleTheme,
  soundsOn,
  onToggleSounds,
  onChangeActor,
  onOpenQuery,
  onOpenConnectAgent,
  onLaunchOrToggleLiveRoom,
  onOpenSettings,
  onChangePassword,
  onSignOut,
}: {
  onOpenNav: () => void;
  activeView: "focus" | "chat" | "meetings" | "tasks" | "node" | "graph";
  workspaceId: string;
  currentNode: WorkNodeSummary | null;
  currentActor: Participant;
  actorOverride: string | null;
  participants: Participant[];
  activeRoom: LiveRoomSession | null;
  theme: "dark" | "light";
  onToggleTheme: () => void;
  soundsOn: boolean;
  onToggleSounds: () => void;
  onChangeActor: (actorId: string | null) => void;
  onOpenQuery: () => void;
  onOpenConnectAgent: () => void;
  onLaunchOrToggleLiveRoom: () => void;
  onOpenSettings: () => void;
  onChangePassword: () => void;
  onSignOut: () => void;
}) {
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const onDown = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) {
        setMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [menuOpen]);

  const humans = participants.filter((p) => p.kind === "human");
  const isSampleWorkspace = workspaceId === "ws-vektor";

  return (
    <header className="flex h-12 shrink-0 items-center justify-between border-b border-zinc-200/70 dark:border-white/[0.06] bg-surface-1 px-3 sm:px-5 gap-2 sm:gap-3">
      {/* Left Breadcrumb */}
      <div className="flex flex-1 items-center gap-2 min-w-0">
        <button
          type="button"
          onClick={onOpenNav}
          className="-ml-1 rounded-md p-1.5 text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-white/[0.08] lg:hidden"
          aria-label="Open navigation"
        >
          <Menu className="h-5 w-5" />
        </button>
        {activeView === "node" && (
          <>
            <span className="hidden 2xl:inline whitespace-nowrap text-[13px] text-zinc-500 dark:text-zinc-400">Projects</span>
            <span className="hidden 2xl:inline text-zinc-300 dark:text-zinc-600">/</span>
          </>
        )}
        <h1 className="truncate text-[14px] font-semibold text-zinc-950 dark:text-zinc-100">
          {activeView === "focus"
            ? "Needs you"
            : activeView === "chat"
            ? "Chat"
            : activeView === "meetings"
            ? "Meetings"
            : activeView === "tasks"
            ? "Tasks"
            : activeView === "graph"
            ? "Map"
            : currentNode?.title || "Choose a project"}
        </h1>
      </div>

      {/* Center Command Palette Trigger */}
      <button
        onClick={onOpenQuery}
        className="hidden md:flex items-center justify-between gap-6 rounded-md border border-zinc-200 dark:border-white/[0.08] bg-zinc-50 dark:bg-white/[0.035] px-3 py-1.5 text-[13px] text-zinc-500 dark:text-zinc-400 hover:border-zinc-300 dark:hover:border-white/[0.16] hover:text-zinc-900 dark:hover:text-zinc-200 transition-colors min-w-[150px] max-w-[320px] flex-1"
      >
        <span className="flex min-w-0 items-center gap-2">
          <Search className="h-3.5 w-3.5 shrink-0 text-zinc-400" />
          <span className="truncate">Search or ask a question</span>
        </span>
        <kbd className="inline-flex items-center gap-0.5 rounded border border-zinc-200 dark:border-white/[0.1] bg-surface-1 px-1.5 py-0.5 text-[11px] text-zinc-500 dark:text-zinc-400">
          <Command className="h-2.5 w-2.5" />K
        </kbd>
      </button>

      {/* Right Actions */}
      <div className="flex items-center gap-1 sm:gap-2 shrink-0">
        <button
          type="button"
          onClick={onOpenQuery}
          className="rounded-md p-1.5 text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-white/[0.08] md:hidden"
          aria-label="Search or ask a question"
        >
          <Search className="h-4 w-4" />
        </button>
        <Button
          size="sm"
          variant="secondary"
          className="hidden sm:inline-flex"
          onClick={onOpenConnectAgent}
          title="Connect Claude Code, Codex, Antigravity, Cursor or another coding agent"
        >
          <Bot className="h-3.5 w-3.5 text-emerald-600 dark:text-emerald-400" />
          <span className="hidden xl:inline">Connect AI agent</span>
        </Button>

        {currentNode && (
          <Button
            size="sm"
            variant={activeRoom ? "emerald" : "secondary"}
            onClick={onLaunchOrToggleLiveRoom}
            aria-label={activeRoom ? "On a call" : "Start a call"}
          >
            {activeRoom ? (
              <>
                <Radio className="h-3.5 w-3.5 animate-pulse" />
                <span className="hidden sm:inline">On a call</span>
              </>
            ) : (
              <>
                <Video className="h-3.5 w-3.5 text-zinc-500 dark:text-zinc-400" />
                <span className="hidden sm:inline">Start a call</span>
              </>
            )}
          </Button>
        )}

        <div className="relative" ref={menuRef}>
          <button
            type="button"
            aria-label="Account menu"
            aria-expanded={menuOpen}
            onClick={() => setMenuOpen((o) => !o)}
            className="flex items-center gap-2 rounded-md border border-transparent pl-1 pr-2 py-1 text-[13px] font-medium text-zinc-800 dark:text-zinc-100 hover:bg-zinc-100 dark:hover:bg-white/[0.08] transition-colors"
          >
            <ParticipantAvatar participant={currentActor} size="xs" />
            <span className="hidden sm:inline">{currentActor.name}</span>
            <span
              className={cn(
                "hidden sm:inline rounded px-1.5 py-[3px] text-[11px] font-medium leading-none",
                currentActor.clearance_level >= 4
                  ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-500/15 dark:text-emerald-200"
                  : currentActor.clearance_level >= 3
                  ? "bg-sky-50 text-sky-800 dark:bg-sky-500/15 dark:text-sky-200"
                  : "bg-amber-50 text-amber-800 dark:bg-amber-500/15 dark:text-amber-200"
              )}
            >
              {clearanceLabel(currentActor.clearance_level)}
            </span>
            <ChevronDown className="h-3 w-3 text-zinc-400" />
          </button>

          {menuOpen && (
            <div className="absolute right-0 top-full z-50 mt-1.5 w-72 rounded-lg border border-zinc-200 dark:border-white/[0.09] bg-surface-1 p-1 shadow-[0_12px_32px_-8px_rgba(19,22,21,0.25)]">
              <div className="px-3 py-2.5 border-b border-zinc-200/70 dark:border-white/[0.07]">
                <div className="flex items-center gap-2.5">
                  <ParticipantAvatar participant={currentActor} size="sm" />
                  <div className="min-w-0 flex-1">
                    <div className="text-[13px] font-semibold text-zinc-950 dark:text-zinc-100 truncate">
                      {currentActor.name}
                    </div>
                    <div className="text-[12px] text-zinc-500 dark:text-zinc-400 truncate">
                      {currentActor.email || currentActor.title}
                      
                    </div>
                  </div>
                </div>
                <div className="mt-2.5 flex items-center justify-between rounded-md bg-zinc-100 dark:bg-white/[0.04] px-2.5 py-1.5 text-[12px] text-zinc-600 dark:text-zinc-300">
                  <span className="flex items-center gap-1.5">
                    <Shield className="h-3 w-3 text-zinc-400" />
                    Access level
                  </span>
                  <span className="font-medium">
                    L{currentActor.clearance_level}, {clearanceLabel(currentActor.clearance_level)}
                  </span>
                </div>
              </div>

              {isSampleWorkspace && humans.length > 1 && (
                <div className="py-1.5 border-b border-zinc-200/70 dark:border-white/[0.07]">
                  <div className="px-3 pb-1 flex items-center justify-between text-[12px] font-medium text-zinc-400">
                    <span>View the sample as</span>
                    {actorOverride && (
                      <button
                        type="button"
                        onClick={() => {
                          onChangeActor(null);
                          setMenuOpen(false);
                        }}
                        className="text-[12px] font-medium text-brand-600 dark:text-brand-400 hover:underline"
                      >
                        Reset
                      </button>
                    )}
                  </div>
                  <div className="space-y-0.5 max-h-40 overflow-y-auto px-1">
                    {humans.map((h) => {
                      const active = currentActor.id === h.id;
                      return (
                        <button
                          key={h.id}
                          type="button"
                          onClick={() => {
                            onChangeActor(h.id);
                            setMenuOpen(false);
                          }}
                          className={cn(
                            "flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] transition-colors",
                            active
                              ? "bg-brand-50 dark:bg-brand-500/15 text-zinc-950 dark:text-white"
                              : "text-zinc-600 dark:text-zinc-300 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05]"
                          )}
                        >
                          <ParticipantAvatar participant={h} size="xs" />
                          <div className="min-w-0 flex-1">
                            <div className="truncate font-medium">{h.name}</div>
                            <div className="truncate text-[11.5px] text-zinc-500">
                              {h.title}
                            </div>
                          </div>
                          <span className="text-[11.5px] tabular-nums text-zinc-400">
                            L{h.clearance_level}
                          </span>
                          {active && (
                            <Check className="h-3.5 w-3.5 text-brand-500 shrink-0" />
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              <div className="pt-1 space-y-0.5 px-1">
                {/* On a phone these two have no room in the bar. */}
                <button
                  type="button"
                  onClick={onToggleSounds}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] font-medium text-zinc-700 dark:text-zinc-200 sm:hidden"
                >
                  {soundsOn ? <Bell className="h-3.5 w-3.5 text-zinc-400" /> : <BellOff className="h-3.5 w-3.5 text-zinc-400" />}
                  {soundsOn ? "Mute notification sounds" : "Unmute notification sounds"}
                </button>
                <button
                  type="button"
                  onClick={onToggleTheme}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] font-medium text-zinc-700 dark:text-zinc-200 sm:hidden"
                >
                  {theme === "dark" ? <Sun className="h-3.5 w-3.5 text-zinc-400" /> : <Moon className="h-3.5 w-3.5 text-zinc-400" />}
                  {theme === "dark" ? "Light mode" : "Dark mode"}
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onOpenSettings();
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] font-medium text-zinc-700 dark:text-zinc-200 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05] transition-colors"
                >
                  <Settings className="h-3.5 w-3.5 text-zinc-400" />
                  Workspace settings
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onChangePassword();
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] font-medium text-zinc-700 dark:text-zinc-200 hover:bg-zinc-900/[0.04] dark:hover:bg-white/[0.05] transition-colors"
                >
                  <KeyRound className="h-3.5 w-3.5 text-zinc-400" />
                  Change password
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen(false);
                    onSignOut();
                  }}
                  className="flex w-full items-center gap-2 rounded-md px-2.5 py-1.5 text-left text-[13px] font-medium text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 transition-colors"
                >
                  <LogOut className="h-3.5 w-3.5" />
                  Sign out
                </button>
              </div>
            </div>
          )}
        </div>

        <button
          onClick={onToggleSounds}
          className="hidden sm:block rounded-md p-1.5 text-zinc-500 dark:text-zinc-400 hover:text-zinc-950 dark:hover:text-zinc-100 hover:bg-zinc-100 dark:hover:bg-white/[0.08] transition-colors"
          aria-label={soundsOn ? "Mute notification sounds" : "Unmute notification sounds"}
          title={soundsOn ? "Mute notification sounds" : "Unmute notification sounds"}
        >
          {soundsOn ? <Bell className="h-3.5 w-3.5" /> : <BellOff className="h-3.5 w-3.5" />}
        </button>

        <button
          onClick={onToggleTheme}
          className="hidden sm:block rounded-md p-1.5 text-zinc-500 dark:text-zinc-400 hover:text-zinc-950 dark:hover:text-zinc-100 hover:bg-zinc-100 dark:hover:bg-white/[0.08] transition-colors"
          aria-label="Toggle theme"
          title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
        >
          {theme === "dark" ? (
            <Sun className="h-3.5 w-3.5" />
          ) : (
            <Moon className="h-3.5 w-3.5" />
          )}
        </button>
      </div>
    </header>
  );
}
