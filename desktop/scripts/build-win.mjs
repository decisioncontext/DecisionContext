#!/usr/bin/env node
import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const desktopRoot = path.resolve(__dirname, "..");

function hasCommand(cmd) {
  const res = spawnSync(process.platform === "win32" ? "where" : "which", [cmd], {
    stdio: "ignore",
  });
  return res.status === 0;
}

const args = ["--win", "nsis", "zip"];

if (process.platform === "linux" && !hasCommand("wine") && !hasCommand("wine64")) {
  console.log(
    "[build-win] Wine not found on Linux host; building Windows NSIS + ZIP with signAndEditExecutable=false."
  );
  args.push("-c.win.signAndEditExecutable=false");
}

// Started with Node itself: Windows cannot run npx.cmd without a shell.
const cli = path.join(desktopRoot, "node_modules", "electron-builder", "cli.js");
const result = spawnSync(process.execPath, [cli, ...args], {
  cwd: desktopRoot,
  stdio: "inherit",
});

process.exit(result.status ?? 1);
