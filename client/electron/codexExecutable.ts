import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import os from "node:os";
import path from "node:path";

/**
 * Resolve a trusted native `codex` binary without invoking a shell.
 * On Windows, prefer native `codex.exe` (e.g. %LOCALAPPDATA%\Programs\OpenAI\Codex\bin\codex.exe)
 * over older npm `.cmd`/`.ps1` shims so `spawn(..., { shell: false })` succeeds cleanly.
 */
export function resolveCodexExecutable(env: NodeJS.ProcessEnv = process.env): string | null {
  const explicit = env.XIXI_CODEX_BIN?.trim();
  if (explicit && existsSync(explicit)) {
    return path.resolve(explicit);
  }

  if (process.platform === "win32") {
    const localAppData = env.LOCALAPPDATA || path.join(os.homedir(), "AppData", "Local");
    const preferredWinPaths = [
      path.join(localAppData, "Programs", "OpenAI", "Codex", "bin", "codex.exe"),
    ];
    for (const candidate of preferredWinPaths) {
      if (existsSync(candidate)) {
        return path.resolve(candidate);
      }
    }
    try {
      const out = execFileSync("where.exe", ["codex.exe"], {
        encoding: "utf8",
        timeout: 4000,
        windowsHide: true,
        stdio: ["ignore", "pipe", "ignore"],
      });
      const first = out
        .split(/\r?\n/)
        .map((line) => line.trim())
        .find((line) => line.toLowerCase().endsWith(".exe") && existsSync(line));
      if (first) {
        return path.resolve(first);
      }
    } catch {
      // Fallback below
    }
  } else {
    try {
      const out = execFileSync("which", ["codex"], {
        encoding: "utf8",
        timeout: 4000,
        stdio: ["ignore", "pipe", "ignore"],
      });
      const first = out
        .split(/\r?\n/)
        .map((line) => line.trim())
        .find((line) => line.length > 0 && existsSync(line));
      if (first) {
        return path.resolve(first);
      }
    } catch {
      // Fallback below
    }
  }

  return null;
}

export function readCodexCliVersion(executablePath: string): string | null {
  try {
    const out = execFileSync(executablePath, ["--version"], {
      encoding: "utf8",
      timeout: 5000,
      windowsHide: true,
      stdio: ["ignore", "pipe", "ignore"],
    });
    const first = out.trim().split(/\r?\n/)[0];
    return first ? first.slice(0, 64) : null;
  } catch {
    return null;
  }
}
