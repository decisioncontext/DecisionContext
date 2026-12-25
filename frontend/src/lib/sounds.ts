"use client";

/**
 * Notification sounds synthesized with Web Audio (no audio files to ship).
 * Browsers only let audio start after a user gesture, so the AudioContext is
 * created/resumed on the first click or keypress. Muting is a per-browser
 * preference stored in localStorage.
 */

const MUTE_KEY = "decisioncontext-sounds-muted";
let ctx: AudioContext | null = null;
let unlockInstalled = false;

export function soundsMuted(): boolean {
  try {
    return window.localStorage.getItem(MUTE_KEY) === "1";
  } catch {
    return false;
  }
}

export function setSoundsMuted(muted: boolean): void {
  try {
    window.localStorage.setItem(MUTE_KEY, muted ? "1" : "0");
  } catch {
    /* storage unavailable: preference lasts for this page only */
  }
  if (muted) stopRing();
}

function audio(): AudioContext | null {
  if (typeof window === "undefined") return null;
  if (!ctx) {
    const Ctor =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!Ctor) return null;
    ctx = new Ctor();
  }
  if (ctx.state === "suspended") void ctx.resume().catch(() => {});
  return ctx;
}

/** Call once at app start: unlocks audio on the first user interaction. */
export function installSoundUnlock(): void {
  if (unlockInstalled || typeof window === "undefined") return;
  unlockInstalled = true;
  const unlock = () => {
    audio();
    window.removeEventListener("pointerdown", unlock);
    window.removeEventListener("keydown", unlock);
  };
  window.addEventListener("pointerdown", unlock);
  window.addEventListener("keydown", unlock);
}

/** One soft sine tone with a quick attack and exponential decay. */
function tone(freq: number, start: number, duration: number, peak = 0.18, type: OscillatorType = "sine") {
  const ac = audio();
  if (!ac) return;
  const t0 = ac.currentTime + start;
  const osc = ac.createOscillator();
  const gain = ac.createGain();
  osc.type = type;
  osc.frequency.setValueAtTime(freq, t0);
  gain.gain.setValueAtTime(0.0001, t0);
  gain.gain.exponentialRampToValueAtTime(peak, t0 + 0.015);
  gain.gain.exponentialRampToValueAtTime(0.0001, t0 + duration);
  osc.connect(gain).connect(ac.destination);
  osc.start(t0);
  osc.stop(t0 + duration + 0.05);
}

/** New chat message: a short two-note "pop". */
export function playMessageSound(): void {
  if (soundsMuted()) return;
  tone(880, 0, 0.12, 0.12);
  tone(1320, 0.07, 0.16, 0.1);
}

/** Someone joined the call you're in: rising pair. */
export function playJoinSound(): void {
  if (soundsMuted()) return;
  tone(523.25, 0, 0.18, 0.14);
  tone(783.99, 0.12, 0.24, 0.14);
}

/** Someone left the call you're in: falling pair. */
export function playLeaveSound(): void {
  if (soundsMuted()) return;
  tone(659.25, 0, 0.18, 0.12);
  tone(440, 0.12, 0.26, 0.12);
}

let ringTimer: ReturnType<typeof setInterval> | null = null;
let ringStop: ReturnType<typeof setTimeout> | null = null;

function ringOnce() {
  // Three-note chime, like a soft phone ring.
  tone(659.25, 0, 0.35, 0.16, "triangle");
  tone(830.61, 0.18, 0.35, 0.16, "triangle");
  tone(987.77, 0.36, 0.5, 0.16, "triangle");
}

/** Incoming call: rings every 2.5s until stopRing() or maxMs elapses. */
export function startRing(maxMs = 30000): void {
  stopRing();
  if (soundsMuted()) return;
  ringOnce();
  ringTimer = setInterval(ringOnce, 2500);
  ringStop = setTimeout(stopRing, maxMs);
}

export function stopRing(): void {
  if (ringTimer) clearInterval(ringTimer);
  if (ringStop) clearTimeout(ringStop);
  ringTimer = null;
  ringStop = null;
}
