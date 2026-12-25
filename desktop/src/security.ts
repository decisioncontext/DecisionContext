import crypto from "node:crypto";
import http from "node:http";
import https from "node:https";
import tls from "node:tls";
import {
  dialog,
  shell,
  type App,
  type BrowserWindow,
  type Certificate,
  type Session,
  type WebContents,
} from "electron";
import {
  ConfigStore,
  getHostPort,
  isSameOrigin,
  normalizeServerUrl,
} from "./config-store";

export interface CertInfo {
  hostPort: string;
  fingerprint: string;
  subjectName: string;
  issuerName: string;
  error: string;
}

export interface ServerProbeResult {
  ok: boolean;
  url?: string;
  service?: string;
  statusCode?: number;
  error?: string;
  needsCertTrust?: boolean;
  certInfo?: CertInfo;
}

const ALLOWED_PERMISSIONS = new Set([
  "media",
  "mediaKeySystem",
  "display-capture",
  "notifications",
  "fullscreen",
  "clipboard-sanitized-write",
  "clipboard-read",
  "speaker-selection",
  "window-management",
]);

const TLS_TRUST_ERROR_CODES = new Set([
  "DEPTH_ZERO_SELF_SIGNED_CERT",
  "SELF_SIGNED_CERT_IN_CHAIN",
  "UNABLE_TO_VERIFY_LEAF_SIGNATURE",
  "ERR_TLS_CERT_ALTNAME_INVALID",
  "CERT_AUTHORITY_INVALID",
  "UNABLE_TO_GET_ISSUER_CERT_LOCALLY",
]);

/**
 * Normalize an Electron Certificate's SHA-256 fingerprint to colon-separated
 * uppercase hex (matching Node's X509Certificate.fingerprint256).
 */
export function normalizeElectronCertFingerprint(cert: Certificate): string {
  if (cert.data) {
    try {
      return new crypto.X509Certificate(cert.data).fingerprint256.toUpperCase();
    } catch {
      // fall through to fingerprint parsing
    }
  }
  const fp = (cert.fingerprint || "").trim();
  if (fp.toLowerCase().startsWith("sha256/")) {
    const b64 = fp.slice("sha256/".length);
    const bytes = Buffer.from(b64, "base64");
    return Array.from(bytes)
      .map((b) => b.toString(16).padStart(2, "0").toUpperCase())
      .join(":");
  }
  return fp.toUpperCase();
}

export function setupCertificateHandling(
  app: App,
  configStore: ConfigStore,
  getMainWindow: () => BrowserWindow | null,
  getAllowedServerUrls: () => string[]
): void {
  const pendingPrompts = new Map<string, Array<(trusted: boolean) => void>>();

  app.on("certificate-error", (event, _wc, url, error, certificate, callback) => {
    let hostPort: string;
    try {
      hostPort = getHostPort(url);
    } catch {
      callback(false);
      return;
    }

    const allowedHosts = new Set(
      getAllowedServerUrls()
        .map((u) => {
          try {
            return getHostPort(u);
          } catch {
            return "";
          }
        })
        .filter(Boolean)
    );

    if (!allowedHosts.has(hostPort)) {
      callback(false);
      return;
    }

    const fingerprint = normalizeElectronCertFingerprint(certificate);
    if (configStore.isCertTrusted(hostPort, fingerprint)) {
      event.preventDefault();
      callback(true);
      return;
    }

    event.preventDefault();
    const promptKey = `${hostPort}:${fingerprint}`;
    const existing = pendingPrompts.get(promptKey);
    if (existing) {
      existing.push(callback);
      return;
    }

    pendingPrompts.set(promptKey, [callback]);

    const parent = getMainWindow() ?? undefined;
    const messageOptions: Electron.MessageBoxOptions = {
      type: "warning",
      title: "Untrusted Server Certificate",
      message: `Verify certificate for ${hostPort}`,
      detail: [
        "DecisionContext could not verify this server's TLS certificate against your OS trust store.",
        "This is expected for local LAN HTTPS sharing (scripts/lan-share.sh).",
        "",
        `Host: ${hostPort}`,
        `Subject: ${certificate.subjectName || "Unknown"}`,
        `Issuer: ${certificate.issuerName || "Unknown"}`,
        `SHA-256: ${fingerprint}`,
        `Error: ${error}`,
      ].join("\n"),
      buttons: ["Cancel", "Trust This Certificate"],
      defaultId: 0,
      cancelId: 0,
      noLink: true,
    };

    const showPromise = parent
      ? dialog.showMessageBox(parent, messageOptions)
      : dialog.showMessageBox(messageOptions);

    showPromise
      .then(({ response }) => {
        const trusted = response === 1;
        if (trusted) {
          configStore.trustCert(hostPort, {
            fingerprint,
            subjectName: certificate.subjectName || hostPort,
            issuerName: certificate.issuerName || "Self-signed",
          });
        }
        const waiters = pendingPrompts.get(promptKey) ?? [];
        pendingPrompts.delete(promptKey);
        for (const cb of waiters) cb(trusted);
      })
      .catch(() => {
        const waiters = pendingPrompts.get(promptKey) ?? [];
        pendingPrompts.delete(promptKey);
        for (const cb of waiters) cb(false);
      });
  });
}

function isOriginAllowed(
  requestingOrigin: string | undefined,
  allowedOrigin: string | null
): boolean {
  if (!requestingOrigin) return false;
  if (requestingOrigin.startsWith("file://")) return true;
  if (!allowedOrigin) return false;
  return isSameOrigin(requestingOrigin, allowedOrigin);
}

export function setupSessionPermissions(
  ses: Session,
  getAllowedOrigin: () => string | null
): void {
  ses.setPermissionRequestHandler((webContents, permission, callback, details) => {
    if (!ALLOWED_PERMISSIONS.has(permission)) {
      callback(false);
      return;
    }
    const reqOrigin = details.requestingUrl || webContents.getURL();
    callback(isOriginAllowed(reqOrigin, getAllowedOrigin()));
  });

  ses.setPermissionCheckHandler((webContents, permission, requestingOrigin, details) => {
    if (!ALLOWED_PERMISSIONS.has(permission)) {
      return false;
    }
    const origin =
      requestingOrigin || details.securityOrigin || webContents?.getURL() || "";
    return isOriginAllowed(origin, getAllowedOrigin());
  });
}

export function attachNavigationGuards(
  webContents: WebContents,
  getAllowedOrigin: () => string | null,
  allowedFileDir?: string
): void {
  webContents.setWindowOpenHandler(({ url }) => {
    const allowedOrigin = getAllowedOrigin();
    if (allowedOrigin && isSameOrigin(url, allowedOrigin)) {
      return { action: "allow" };
    }
    if (/^https?:\/\//i.test(url)) {
      void shell.openExternal(url);
    }
    return { action: "deny" };
  });

  webContents.on("will-navigate", (event, url) => {
    const allowedOrigin = getAllowedOrigin();
    if (allowedOrigin && isSameOrigin(url, allowedOrigin)) {
      return;
    }
    if (allowedFileDir && url.startsWith("file://")) {
      return;
    }
    event.preventDefault();
    if (/^https?:\/\//i.test(url)) {
      void shell.openExternal(url);
    }
  });
}

function inspectTlsCert(
  hostname: string,
  port: number
): Promise<{ fingerprint: string; subjectName: string; issuerName: string }> {
  return new Promise((resolve, reject) => {
    const socket = tls.connect(
      // Only reads the certificate, to show its fingerprint before the user trusts it. Nothing is sent.
      // nosemgrep: problem-based-packs.insecure-transport.js-node.bypass-tls-verification.bypass-tls-verification
      {
        host: hostname,
        port,
        servername: hostname,
        rejectUnauthorized: false,
      },
      () => {
        try {
          const x509 = socket.getPeerX509Certificate();
          if (!x509) {
            socket.destroy();
            reject(new Error("Server did not present a TLS certificate."));
            return;
          }
          const info = {
            fingerprint: x509.fingerprint256.toUpperCase(),
            subjectName: x509.subject || hostname,
            issuerName: x509.issuer || "Unknown",
          };
          socket.end();
          resolve(info);
        } catch (err) {
          socket.destroy();
          reject(err);
        }
      }
    );
    socket.setTimeout(5000, () => {
      socket.destroy();
      reject(new Error("Timed out inspecting TLS certificate."));
    });
    socket.on("error", reject);
  });
}

function httpGetJson(
  targetUrl: string,
  pinnedFingerprint?: string
): Promise<{ statusCode: number; body: string }> {
  return new Promise((resolve, reject) => {
    const u = new URL(targetUrl);
    const isHttps = u.protocol === "https:";
    const mod = isHttps ? https : http;

    const options: https.RequestOptions = {
      protocol: u.protocol,
      hostname: u.hostname,
      port: u.port || (isHttps ? 443 : 80),
      path: `${u.pathname}${u.search}`,
      method: "GET",
      timeout: 6000,
      headers: {
        Accept: "application/json, text/html",
      },
    };

    if (isHttps && pinnedFingerprint) {
      // Only relax CA chain when we explicitly verify the exact pinned SHA-256 fingerprint.
      options.rejectUnauthorized = false;
    }

    const req = mod.request(options, (res) => {
      const chunks: Buffer[] = [];
      res.on("data", (c: Buffer) => chunks.push(c));
      res.on("end", () => {
        resolve({
          statusCode: res.statusCode ?? 0,
          body: Buffer.concat(chunks).toString("utf8"),
        });
      });
    });

    if (isHttps && pinnedFingerprint) {
      req.on("socket", (socket) => {
        socket.on("secureConnect", () => {
          const tlsSocket = socket as tls.TLSSocket;
          const x509 = tlsSocket.getPeerX509Certificate();
          const actual = x509?.fingerprint256.toUpperCase() ?? "";
          if (actual !== pinnedFingerprint.toUpperCase()) {
            req.destroy(
              new Error(
                `Certificate fingerprint mismatch (expected ${pinnedFingerprint}, got ${actual || "none"})`
              )
            );
          }
        });
      });
    }

    req.on("timeout", () => {
      req.destroy(new Error("Connection timed out after 6 seconds."));
    });
    req.on("error", reject);
    req.end();
  });
}

export async function probeServer(
  rawUrl: string,
  configStore: ConfigStore
): Promise<ServerProbeResult> {
  let normalized: string;
  try {
    normalized = normalizeServerUrl(rawUrl);
  } catch (err) {
    return {
      ok: false,
      error: err instanceof Error ? err.message : "Invalid server URL.",
    };
  }

  const u = new URL(normalized);
  const hostPort = getHostPort(normalized);
  const healthUrl = `${normalized}/api/health`;

  const tryFetch = async (pinnedFingerprint?: string): Promise<ServerProbeResult> => {
    let res = await httpGetJson(healthUrl, pinnedFingerprint);
    if (res.statusCode === 404) {
      res = await httpGetJson(`${normalized}/`, pinnedFingerprint);
    }

    if (res.statusCode >= 200 && res.statusCode < 400) {
      let service: string | undefined;
      try {
        const parsed = JSON.parse(res.body) as { service?: string };
        service = parsed.service;
      } catch {
        // HTML fallback is fine
      }
      return {
        ok: true,
        url: normalized,
        service: service || "decisioncontext",
        statusCode: res.statusCode,
      };
    }

    return {
      ok: false,
      url: normalized,
      statusCode: res.statusCode,
      error: `Server responded with HTTP ${res.statusCode}.`,
    };
  };

  try {
    return await tryFetch();
  } catch (err) {
    const nodeErr = err as NodeJS.ErrnoException;
    const code = nodeErr?.code || "";
    const msg = nodeErr?.message || String(err);

    const isTlsTrustError =
      u.protocol === "https:" &&
      (TLS_TRUST_ERROR_CODES.has(code) ||
        /self-signed|certificate|unable to verify/i.test(msg));

    if (!isTlsTrustError) {
      return { ok: false, url: normalized, error: msg };
    }

    try {
      const port = Number(u.port || 443);
      const cert = await inspectTlsCert(u.hostname, port);
      if (configStore.isCertTrusted(hostPort, cert.fingerprint)) {
        return await tryFetch(cert.fingerprint);
      }
      return {
        ok: false,
        url: normalized,
        needsCertTrust: true,
        error: msg,
        certInfo: {
          hostPort,
          fingerprint: cert.fingerprint,
          subjectName: cert.subjectName,
          issuerName: cert.issuerName,
          error: code || msg,
        },
      };
    } catch (tlsErr) {
      return {
        ok: false,
        url: normalized,
        error: tlsErr instanceof Error ? tlsErr.message : msg,
      };
    }
  }
}
