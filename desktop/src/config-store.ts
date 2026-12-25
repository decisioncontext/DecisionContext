import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";

export interface ServerEntry {
  id: string;
  name: string;
  url: string;
  lastUsedAt: string;
}

export interface TrustedCertEntry {
  fingerprint: string;
  subjectName: string;
  issuerName: string;
  trustedAt: string;
}

export interface WindowBounds {
  width: number;
  height: number;
  x?: number;
  y?: number;
  isMaximized?: boolean;
}

export interface DesktopPreferences {
  minimizeToTray: boolean;
  launchOnLogin: boolean;
}

export interface DesktopConfig {
  servers: ServerEntry[];
  activeServerId: string | null;
  trustedCerts: Record<string, TrustedCertEntry>;
  windowBounds: WindowBounds;
  minimizeToTray: boolean;
  launchOnLogin: boolean;
}

export interface DeepLinkTarget {
  nodeId?: string;
  roomId?: string;
  invite?: string;
  pathQuery: string;
}

const VALID_ID_RE = /^[A-Za-z0-9._-]{1,128}$/;
const DEFAULT_CONFIG: DesktopConfig = {
  servers: [],
  activeServerId: null,
  trustedCerts: {},
  windowBounds: { width: 1360, height: 860, isMaximized: false },
  minimizeToTray: true,
  launchOnLogin: false,
};

/**
 * Normalize and validate a user-entered DecisionContext server URL.
 * Defaults to http:// for local loopback / dev ports (3001/8001) and https:// otherwise.
 */
export function normalizeServerUrl(raw: string): string {
  const trimmed = (raw ?? "").trim();
  if (!trimmed) {
    throw new Error("Server URL cannot be empty.");
  }

  let candidate = trimmed;
  const hasScheme = /^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(candidate);
  if (hasScheme) {
    if (!/^https?:\/\//i.test(candidate)) {
      throw new Error("Only http:// and https:// server URLs are supported.");
    }
  } else {
    const isLocalDev =
      /^(localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(?:\/|$)/i.test(candidate) ||
      /^\d{1,3}(?:\.\d{1,3}){3}:(3001|8001)(?:\/|$)/.test(candidate);
    candidate = `${isLocalDev ? "http" : "https"}://${candidate}`;
  }

  let parsed: URL;
  try {
    parsed = new URL(candidate);
  } catch {
    throw new Error("Invalid server URL format.");
  }

  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("Only http:// and https:// server URLs are supported.");
  }
  if (!parsed.hostname) {
    throw new Error("Server URL must include a hostname.");
  }
  if (parsed.username || parsed.password) {
    throw new Error("Server URL must not contain embedded credentials.");
  }

  const cleanPath = parsed.pathname.replace(/\/+$/, "");
  return cleanPath && cleanPath !== "/" ? `${parsed.origin}${cleanPath}` : parsed.origin;
}

/**
 * Compare two URLs for identical origin (scheme + host + port).
 */
export function isSameOrigin(urlA: string, urlB: string): boolean {
  try {
    return new URL(urlA).origin === new URL(urlB).origin;
  } catch {
    return false;
  }
}

/**
 * Return normalized `hostname:port` (including default 80/443) for per-host cert pinning.
 */
export function getHostPort(rawUrl: string): string {
  const parsed = new URL(rawUrl);
  const port = parsed.port || (parsed.protocol === "https:" ? "443" : "80");
  return `${parsed.hostname.toLowerCase()}:${port}`;
}

/**
 * Parse a `decisioncontext://` deep link into a validated relative path/query for the web app.
 * Supported forms:
 *   decisioncontext://open?node=<id>&room=<id>
 *   decisioncontext://?room=<id>
 *   decisioncontext://room/<id>
 *   decisioncontext://node/<id>
 *   decisioncontext://invite/<token>
 */
export function parseDeepLink(rawUrl: string): DeepLinkTarget | null {
  const trimmed = (rawUrl || "").trim();
  if (!/^decisioncontext:\/\//i.test(trimmed)) {
    return null;
  }

  // WHATWG URL requires schemes to start with an ASCII letter, so normalize
  // `decisioncontext://...` onto a synthetic https origin for safe path/query parsing.
  let parsed: URL;
  try {
    parsed = new URL(trimmed.replace(/^decisioncontext:\/\//i, "https://_deep_link_/"));
  } catch {
    return null;
  }

  let nodeId = parsed.searchParams.get("node") ?? undefined;
  let roomId = parsed.searchParams.get("room") ?? undefined;
  let invite = parsed.searchParams.get("invite") ?? undefined;

  const segments = parsed.pathname
    .split("/")
    .map((s) => s.trim())
    .filter(Boolean);

  const action = (segments[0] || "").toLowerCase();
  if (action === "room" && segments[1]) {
    roomId = segments[1];
  } else if (action === "node" && segments[1]) {
    nodeId = segments[1];
  } else if (action === "invite" && segments[1]) {
    invite = segments[1];
  } else if (action && action !== "open") {
    return null;
  }

  if (nodeId && !VALID_ID_RE.test(nodeId)) nodeId = undefined;
  if (roomId && !VALID_ID_RE.test(roomId)) roomId = undefined;
  if (invite && !VALID_ID_RE.test(invite)) invite = undefined;

  if (!nodeId && !roomId && !invite) {
    return null;
  }

  const params = new URLSearchParams();
  if (nodeId) params.set("node", nodeId);
  if (roomId) params.set("room", roomId);
  if (invite) params.set("invite", invite);

  return {
    nodeId,
    roomId,
    invite,
    pathQuery: `/?${params.toString()}`,
  };
}

function defaultServerName(normalizedUrl: string): string {
  try {
    const u = new URL(normalizedUrl);
    if (u.hostname === "127.0.0.1" || u.hostname === "localhost") {
      return `Local (${u.host})`;
    }
    return u.host;
  } catch {
    return normalizedUrl;
  }
}

export class ConfigStore {
  private readonly filePath: string;
  private config: DesktopConfig;

  constructor(filePath: string) {
    this.filePath = filePath;
    this.config = this.load();
  }

  load(): DesktopConfig {
    try {
      if (!fs.existsSync(this.filePath)) {
        return structuredClone(DEFAULT_CONFIG);
      }
      const raw = fs.readFileSync(this.filePath, "utf8");
      const parsed = JSON.parse(raw) as Partial<DesktopConfig>;
      this.config = {
        servers: Array.isArray(parsed.servers) ? parsed.servers : [],
        activeServerId:
          typeof parsed.activeServerId === "string" ? parsed.activeServerId : null,
        trustedCerts:
          parsed.trustedCerts && typeof parsed.trustedCerts === "object"
            ? parsed.trustedCerts
            : {},
        windowBounds: {
          width: parsed.windowBounds?.width ?? DEFAULT_CONFIG.windowBounds.width,
          height: parsed.windowBounds?.height ?? DEFAULT_CONFIG.windowBounds.height,
          x: parsed.windowBounds?.x,
          y: parsed.windowBounds?.y,
          isMaximized: Boolean(parsed.windowBounds?.isMaximized),
        },
        minimizeToTray:
          typeof parsed.minimizeToTray === "boolean"
            ? parsed.minimizeToTray
            : DEFAULT_CONFIG.minimizeToTray,
        launchOnLogin:
          typeof parsed.launchOnLogin === "boolean"
            ? parsed.launchOnLogin
            : DEFAULT_CONFIG.launchOnLogin,
      };
      return this.getConfig();
    } catch {
      this.config = structuredClone(DEFAULT_CONFIG);
      return this.getConfig();
    }
  }

  save(): void {
    const dir = path.dirname(this.filePath);
    fs.mkdirSync(dir, { recursive: true });
    const tmpPath = `${this.filePath}.tmp`;
    fs.writeFileSync(tmpPath, JSON.stringify(this.config, null, 2), "utf8");
    fs.renameSync(tmpPath, this.filePath);
  }

  getConfig(): DesktopConfig {
    return structuredClone(this.config);
  }

  upsertServer(rawUrl: string, name?: string): ServerEntry {
    const normalized = normalizeServerUrl(rawUrl);
    const now = new Date().toISOString();
    const existing = this.config.servers.find((s) => s.url === normalized);
    if (existing) {
      if (name && name.trim()) {
        existing.name = name.trim();
      }
      existing.lastUsedAt = now;
      this.config.servers = [
        existing,
        ...this.config.servers.filter((s) => s.id !== existing.id),
      ].slice(0, 20);
      this.save();
      return { ...existing };
    }

    const entry: ServerEntry = {
      id: crypto.randomUUID(),
      name: name?.trim() || defaultServerName(normalized),
      url: normalized,
      lastUsedAt: now,
    };
    this.config.servers = [entry, ...this.config.servers].slice(0, 20);
    this.save();
    return { ...entry };
  }

  removeServer(id: string): void {
    this.config.servers = this.config.servers.filter((s) => s.id !== id);
    if (this.config.activeServerId === id) {
      this.config.activeServerId = null;
    }
    this.save();
  }

  setActiveServer(id: string | null): ServerEntry | null {
    if (id === null) {
      this.config.activeServerId = null;
      this.save();
      return null;
    }
    const found = this.config.servers.find((s) => s.id === id);
    if (!found) {
      throw new Error(`Unknown server id: ${id}`);
    }
    found.lastUsedAt = new Date().toISOString();
    this.config.activeServerId = found.id;
    this.save();
    return { ...found };
  }

  getActiveServer(): ServerEntry | null {
    if (!this.config.activeServerId) return null;
    const found = this.config.servers.find((s) => s.id === this.config.activeServerId);
    return found ? { ...found } : null;
  }

  trustCert(
    hostPort: string,
    cert: { fingerprint: string; subjectName: string; issuerName: string }
  ): void {
    const key = hostPort.toLowerCase();
    this.config.trustedCerts[key] = {
      fingerprint: cert.fingerprint.toUpperCase(),
      subjectName: cert.subjectName,
      issuerName: cert.issuerName,
      trustedAt: new Date().toISOString(),
    };
    this.save();
  }

  isCertTrusted(hostPort: string, fingerprint: string): boolean {
    const entry = this.config.trustedCerts[hostPort.toLowerCase()];
    if (!entry) return false;
    return entry.fingerprint.toUpperCase() === fingerprint.toUpperCase();
  }

  clearTrustedCerts(): void {
    this.config.trustedCerts = {};
    this.save();
  }

  setWindowBounds(bounds: WindowBounds): void {
    this.config.windowBounds = {
      width: Math.max(600, Math.round(bounds.width)),
      height: Math.max(480, Math.round(bounds.height)),
      x: typeof bounds.x === "number" ? Math.round(bounds.x) : undefined,
      y: typeof bounds.y === "number" ? Math.round(bounds.y) : undefined,
      isMaximized: Boolean(bounds.isMaximized),
    };
    this.save();
  }

  updatePreferences(prefs: Partial<DesktopPreferences>): DesktopPreferences {
    if (typeof prefs.minimizeToTray === "boolean") {
      this.config.minimizeToTray = prefs.minimizeToTray;
    }
    if (typeof prefs.launchOnLogin === "boolean") {
      this.config.launchOnLogin = prefs.launchOnLogin;
    }
    this.save();
    return {
      minimizeToTray: this.config.minimizeToTray,
      launchOnLogin: this.config.launchOnLogin,
    };
  }
}
