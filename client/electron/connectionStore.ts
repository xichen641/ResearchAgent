import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import type { ConnectionConfigPublic, ConnectionSaveInput } from "../shared/ipc";

export interface SafeStorageLike {
  isEncryptionAvailable: () => boolean;
  encryptString: (plainText: string) => Buffer;
  decryptString: (encrypted: Buffer) => string;
}

interface PersistedConnectionRecord {
  serverBaseUrl: string;
  encryptedTokenBase64: string | null;
}

export interface ResolvedConnectionCredentials {
  serverBaseUrl: string;
  bearerToken: string | null;
}

export function normalizeServerBaseUrl(raw: string): string {
  const trimmed = raw.trim().replace(/\/+$/, "");
  if (!trimmed) {
    return "http://127.0.0.1:8000";
  }
  const parsed = new URL(trimmed);
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new Error("服务器地址仅支持 http:// 或 https:// 协议");
  }
  if (parsed.username || parsed.password) {
    throw new Error("禁止在服务器 URL 中嵌入用户名或密码");
  }
  return parsed.toString().replace(/\/+$/, "");
}

export class ConnectionStore {
  private readonly filePath: string;
  private readonly safeStorage: SafeStorageLike;

  constructor(userDataDir: string, safeStorage: SafeStorageLike) {
    this.filePath = path.join(userDataDir, "xixi-connection.enc.json");
    this.safeStorage = safeStorage;
  }

  private readRecord(): PersistedConnectionRecord {
    if (!existsSync(this.filePath)) {
      return { serverBaseUrl: "http://127.0.0.1:8000", encryptedTokenBase64: null };
    }
    try {
      const parsed = JSON.parse(readFileSync(this.filePath, "utf8")) as Partial<PersistedConnectionRecord>;
      return {
        serverBaseUrl: typeof parsed.serverBaseUrl === "string" && parsed.serverBaseUrl
          ? parsed.serverBaseUrl
          : "http://127.0.0.1:8000",
        encryptedTokenBase64: typeof parsed.encryptedTokenBase64 === "string"
          ? parsed.encryptedTokenBase64
          : null,
      };
    } catch {
      return { serverBaseUrl: "http://127.0.0.1:8000", encryptedTokenBase64: null };
    }
  }

  private writeRecord(record: PersistedConnectionRecord): void {
    mkdirSync(path.dirname(this.filePath), { recursive: true });
    writeFileSync(this.filePath, JSON.stringify(record, null, 2), {
      encoding: "utf8",
      mode: 0o600,
    });
  }

  getPublicConfig(): ConnectionConfigPublic {
    const rec = this.readRecord();
    const available = this.safeStorage.isEncryptionAvailable();
    return {
      serverBaseUrl: rec.serverBaseUrl,
      hasToken: Boolean(rec.encryptedTokenBase64),
      encryptionBackend: available ? "safeStorage" : "unavailable",
    };
  }

  getCredentials(): ResolvedConnectionCredentials {
    const rec = this.readRecord();
    let bearerToken: string | null = null;
    if (rec.encryptedTokenBase64) {
      if (!this.safeStorage.isEncryptionAvailable()) {
        throw new Error("系统钥匙串 safeStorage 当前不可用，无法解密服务器令牌");
      }
      bearerToken = this.safeStorage.decryptString(
        Buffer.from(rec.encryptedTokenBase64, "base64"),
      );
    }
    return { serverBaseUrl: rec.serverBaseUrl, bearerToken };
  }

  saveConfig(input: ConnectionSaveInput): ConnectionConfigPublic {
    const prev = this.readRecord();
    const serverBaseUrl = normalizeServerBaseUrl(input.serverBaseUrl);
    let encryptedTokenBase64 = prev.encryptedTokenBase64;

    if (typeof input.bearerToken === "string" && input.bearerToken.trim() !== "") {
      if (!this.safeStorage.isEncryptionAvailable()) {
        throw new Error("系统钥匙串 safeStorage 不可用，拒绝明文落盘 Bearer Token");
      }
      const cipher = this.safeStorage.encryptString(input.bearerToken.trim());
      encryptedTokenBase64 = cipher.toString("base64");
    }

    this.writeRecord({ serverBaseUrl, encryptedTokenBase64 });
    return this.getPublicConfig();
  }

  clearToken(): ConnectionConfigPublic {
    const prev = this.readRecord();
    this.writeRecord({ serverBaseUrl: prev.serverBaseUrl, encryptedTokenBase64: null });
    return this.getPublicConfig();
  }
}
