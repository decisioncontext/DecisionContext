import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";

import {
  ConfigStore,
  getHostPort,
  isSameOrigin,
  normalizeServerUrl,
  parseDeepLink,
} from "../dist-electron/config-store.js";

test("normalizeServerUrl normalizes local and remote URLs", () => {
  assert.equal(normalizeServerUrl("http://localhost:3001/"), "http://localhost:3001");
  assert.equal(normalizeServerUrl("127.0.0.1:3001"), "http://127.0.0.1:3001");
  assert.equal(normalizeServerUrl("192.168.1.40:3001/"), "http://192.168.1.40:3001");
  assert.equal(normalizeServerUrl("workspace.example.com"), "https://workspace.example.com");
  assert.equal(
    normalizeServerUrl("https://192.168.1.10:8443///"),
    "https://192.168.1.10:8443"
  );
  assert.equal(
    normalizeServerUrl("https://app.example.com/team/?foo=1#bar"),
    "https://app.example.com/team"
  );
});

test("normalizeServerUrl rejects unsafe or invalid URLs", () => {
  assert.throws(() => normalizeServerUrl(""), /empty/i);
  assert.throws(() => normalizeServerUrl("javascript:alert(1)"), /http/i);
  assert.throws(() => normalizeServerUrl("file:///etc/passwd"), /http/i);
  assert.throws(() => normalizeServerUrl("data:text/html,hi"), /http/i);
  assert.throws(() => normalizeServerUrl("https://user:pass@example.com"), /credentials/i);
});

test("isSameOrigin and getHostPort behave consistently", () => {
  assert.equal(isSameOrigin("https://a.example.com:8443/x", "https://a.example.com:8443/y"), true);
  assert.equal(isSameOrigin("http://a.example.com:3001", "https://a.example.com:3001"), false);
  assert.equal(getHostPort("https://Lan.Local"), "lan.local:443");
  assert.equal(getHostPort("http://127.0.0.1:3001/api"), "127.0.0.1:3001");
});

test("parseDeepLink parses supported decisioncontext:// routes safely", () => {
  assert.deepEqual(parseDeepLink("decisioncontext://open?node=n1&room=r1"), {
    nodeId: "n1",
    roomId: "r1",
    invite: undefined,
    pathQuery: "/?node=n1&room=r1",
  });

  assert.deepEqual(parseDeepLink("decisioncontext://?room=abc_123"), {
    nodeId: undefined,
    roomId: "abc_123",
    invite: undefined,
    pathQuery: "/?room=abc_123",
  });

  assert.deepEqual(parseDeepLink("decisioncontext://room/room_42"), {
    nodeId: undefined,
    roomId: "room_42",
    invite: undefined,
    pathQuery: "/?room=room_42",
  });

  assert.deepEqual(parseDeepLink("decisioncontext://node/node-7"), {
    nodeId: "node-7",
    roomId: undefined,
    invite: undefined,
    pathQuery: "/?node=node-7",
  });

  assert.deepEqual(parseDeepLink("decisioncontext://invite/tok_99"), {
    nodeId: undefined,
    roomId: undefined,
    invite: "tok_99",
    pathQuery: "/?invite=tok_99",
  });

  assert.equal(parseDeepLink("https://example.com/?room=r1"), null);
  assert.equal(parseDeepLink("decisioncontext://open?room=bad/value"), null);
  assert.equal(parseDeepLink("decisioncontext://unknown/123"), null);
});

test("ConfigStore persists servers, pinned certs, bounds, and preferences", () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "decisioncontext-desktop-test-"));
  const cfgPath = path.join(tmpDir, "config.json");

  try {
    const store = new ConfigStore(cfgPath);
    assert.equal(store.getActiveServer(), null);

    const local = store.upsertServer("http://127.0.0.1:3001/", "Local Dev");
    const lan = store.upsertServer("https://192.168.1.50:8443", "LAN");
    assert.equal(store.getConfig().servers.length, 2);

    // Upserting same normalized URL deduplicates and updates name
    const localUpdated = store.upsertServer("127.0.0.1:3001", "Local Renamed");
    assert.equal(localUpdated.id, local.id);
    assert.equal(store.getConfig().servers.length, 2);

    store.setActiveServer(lan.id);
    assert.equal(store.getActiveServer()?.url, "https://192.168.1.50:8443");

    store.trustCert("192.168.1.50:8443", {
      fingerprint: "aa:bb:cc",
      subjectName: "CN=192.168.1.50",
      issuerName: "CN=DecisionContext Local CA",
    });
    assert.equal(store.isCertTrusted("192.168.1.50:8443", "AA:BB:CC"), true);
    assert.equal(store.isCertTrusted("192.168.1.50:8443", "DD:EE:FF"), false);

    store.setWindowBounds({ width: 1200, height: 800, x: 50, y: 60, isMaximized: true });
    store.updatePreferences({ minimizeToTray: false, launchOnLogin: true });

    // Reload from disk in a fresh ConfigStore instance
    const reloaded = new ConfigStore(cfgPath);
    assert.equal(reloaded.getActiveServer()?.id, lan.id);
    assert.equal(reloaded.isCertTrusted("192.168.1.50:8443", "AA:BB:CC"), true);
    assert.deepEqual(reloaded.getConfig().windowBounds, {
      width: 1200,
      height: 800,
      x: 50,
      y: 60,
      isMaximized: true,
    });
    assert.equal(reloaded.getConfig().minimizeToTray, false);
    assert.equal(reloaded.getConfig().launchOnLogin, true);

    reloaded.removeServer(lan.id);
    assert.equal(reloaded.getActiveServer(), null);
    assert.equal(reloaded.getConfig().servers.length, 1);

    reloaded.clearTrustedCerts();
    assert.equal(reloaded.isCertTrusted("192.168.1.50:8443", "AA:BB:CC"), false);
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
