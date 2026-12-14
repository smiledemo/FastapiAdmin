// IndexedDB contains sealed data only. The key lives in the current authenticated tab.
const dbName = "hospital-scan-recovery";
const storeName = "drafts";
const keyName = "hospital.scan.tab";
const logoutName = "hospital.scan.revoked";
export const scanClearedEvent = "hospital-scan-cleared";
const lifetime = 8 * 60 * 60 * 1000;
const encoder = new TextEncoder();
const decoder = new TextDecoder();

type TabKey = { scope: string; slot: string; secret: string };
type Sealed = { iv: Uint8Array<ArrayBuffer>; body: Blob };
type Entry = {
  slot: string;
  scope: string;
  expiresAt: number;
  revision: number;
  metadata: Sealed;
  files: Sealed[];
};

export class ScanVaultConflict extends Error {}

const expiryTimers = new Map<string, ReturnType<typeof setTimeout>>();
function reapAtExpiry(slot: string, deadline: number) {
  if (expiryTimers.has(slot)) clearTimeout(expiryTimers.get(slot));
  expiryTimers.set(
    slot,
    setTimeout(
      () => {
        expiryTimers.delete(slot);
        void prune().catch(() => {});
      },
      Math.max(0, deadline - Date.now())
    )
  );
}

export type ScanVault<T> = {
  read: () => Promise<{ state: T; files: File[]; expiresAt: number } | undefined>;
  save: (state: T, files: File[]) => Promise<number>;
  clear: () => Promise<void>;
};
type FileDescriptor = { name: string; type: string; modified: number; nonce: string };
type Payload<T> = { state: T; files: FileDescriptor[] };

export function scanSessionId(token: string): string | undefined {
  try {
    const payload = token.split(".")[1]?.replace(/-/g, "+").replace(/_/g, "/");
    if (!payload) return undefined;
    const { sub } = JSON.parse(atob(payload)) as { sub?: unknown };
    return typeof sub === "string" && /^[a-f0-9-]{32,36}$/i.test(sub) ? sub : undefined;
  } catch {
    return undefined;
  }
}

function tabKey(): TabKey | undefined {
  try {
    const value = sessionStorage.getItem(keyName);
    return value ? (JSON.parse(value) as TabKey) : undefined;
  } catch {
    return undefined;
  }
}

function randomHex(bytes: number) {
  return Array.from(crypto.getRandomValues(new Uint8Array(bytes)), (byte) =>
    byte.toString(16).padStart(2, "0")
  ).join("");
}

async function scopeFor(session: string) {
  const digest = await crypto.subtle.digest("SHA-256", encoder.encode(session));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function database(create = true): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(dbName, 1);
    request.onupgradeneeded = () => {
      if (!create) {
        request.transaction?.abort();
        return;
      }
      request.result.createObjectStore(storeName, { keyPath: "slot" });
    };
    request.onerror = () => reject(request.error);
    request.onsuccess = () => resolve(request.result);
  });
}

async function transaction<T>(
  mode: IDBTransactionMode,
  run: (
    store: IDBObjectStore,
    result: (value: T) => void,
    fail: (reason?: unknown) => void
  ) => void,
  create = true
): Promise<T> {
  const db = await database(create);
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(storeName, mode);
      let value: T;
      let cause: unknown;
      tx.oncomplete = () => resolve(value);
      tx.onabort = () => reject(cause || tx.error || new Error("Scan storage cancelled"));
      tx.onerror = () => reject(tx.error);
      run(
        tx.objectStore(storeName),
        (result) => {
          value = result;
        },
        (reason) => {
          cause = reason;
          tx.abort();
        }
      );
    });
  } finally {
    db.close();
  }
}

function prune(scope?: string, slot?: string) {
  return transaction<void>(
    "readwrite",
    (store) => {
      const cursor = store.openCursor();
      cursor.onsuccess = () => {
        const row = cursor.result;
        if (!row) return;
        const entry = row.value as Entry;
        if (
          entry.expiresAt <= Date.now() ||
          (scope && entry.scope === scope) ||
          entry.slot === slot
        )
          row.delete();
        row.continue();
      };
    },
    false
  );
}

function clearTab(scope?: string) {
  const current = tabKey();
  if (current && (!scope || current.scope === scope)) {
    try {
      sessionStorage.removeItem(keyName);
    } catch {
      /* Browser storage unavailable. */
    }
    window.dispatchEvent(new Event(scanClearedEvent));
  }
}

export function purgeScanSession(session?: string): void {
  const current = tabKey();
  if (current) markRevoked(current.scope);
  clearTab();
  if (!current) window.dispatchEvent(new Event(scanClearedEvent));
  if (current) void prune(current.scope).catch(() => {});
  if (!session || !globalThis.crypto?.subtle || !globalThis.indexedDB) return;
  void scopeFor(session)
    .then((scope) => {
      try {
        markRevoked(scope);
      } finally {
        void prune(scope).catch(() => {});
      }
    })
    .catch(() => {});
}

function markRevoked(scope: string) {
  try {
    localStorage.setItem(`${logoutName}:${scope}`, String(Date.now() + lifetime));
    localStorage.setItem(logoutName, `${scope}:${randomHex(8)}`);
  } catch {
    // The current tab still clears its key if storage is unavailable.
  }
}

function revoked(scope: string) {
  const name = `${logoutName}:${scope}`;
  const deadline = Number(localStorage.getItem(name));
  if (deadline > Date.now()) return true;
  if (deadline) localStorage.removeItem(name);
  return localStorage.getItem(logoutName)?.split(":")[0] === scope;
}

if (typeof window !== "undefined") {
  window.addEventListener("pageshow", () => {
    void prune().catch(() => {});
  });
  window.addEventListener("storage", (event) => {
    if (event.key === logoutName && event.newValue) clearTab(event.newValue.split(":")[0]);
  });
}

export async function openScanVault<T>(
  session: string,
  { fork = false } = {}
): Promise<ScanVault<T>> {
  if (!globalThis.crypto?.subtle || !globalThis.indexedDB)
    throw new Error("Encrypted scan storage unavailable");
  const scope = await scopeFor(session);
  if (revoked(scope)) throw new Error("Scan session ended");
  let identity = tabKey();
  if (identity?.scope !== scope || fork) {
    const old = identity;
    identity = { scope, slot: randomHex(16), secret: randomHex(32) };
    sessionStorage.setItem(keyName, JSON.stringify(identity));
    if (old && old.scope !== scope) void prune(undefined, old.slot).catch(() => {});
  }
  return openVault<T>(identity);
}

export async function openPreparedScanVault<T>(session: string): Promise<ScanVault<T>> {
  const identity = tabKey();
  if (!identity || identity.scope !== (await scopeFor(session)) || revoked(identity.scope))
    throw new Error("Scan session unavailable");
  return openVault<T>(identity);
}

async function openVault<T>({ slot, scope, secret }: TabKey): Promise<ScanVault<T>> {
  const key = await crypto.subtle.importKey(
    "raw",
    Uint8Array.from(secret.match(/.{2}/g) || [], (hex) => Number.parseInt(hex, 16)),
    { name: "AES-GCM" },
    false,
    ["encrypt", "decrypt"]
  );
  const active = () => {
    if (tabKey()?.slot !== slot || revoked(scope)) throw new Error("Scan session ended");
  };
  const aad = (label: string) => encoder.encode(`scan-v1:${scope}:${slot}:${label}`);
  const sealedFiles = new WeakMap<File, Promise<Sealed>>();
  let revision = 0;
  let expiresAt = 0;

  async function seal(buffer: ArrayBuffer, label: string): Promise<Sealed> {
    const iv = crypto.getRandomValues(new Uint8Array(12));
    const encrypted = await crypto.subtle.encrypt(
      { name: "AES-GCM", iv, additionalData: aad(label) },
      key,
      buffer
    );
    return { iv, body: new Blob([encrypted]) };
  }

  async function unseal(ciphertext: Sealed, label: string) {
    return crypto.subtle.decrypt(
      { name: "AES-GCM", iv: ciphertext.iv, additionalData: aad(label) },
      key,
      await ciphertext.body.arrayBuffer()
    );
  }

  const envelopeLabel = (expiry: number, rev: number) => `metadata:${expiry}:${rev}`;

  return {
    async read() {
      active();
      await prune().catch(() => {});
      const row = await transaction<Entry | undefined>("readonly", (store, result) => {
        const req = store.get(slot);
        req.onsuccess = () => result(req.result as Entry | undefined);
      });
      if (!row || row.scope !== scope || row.expiresAt <= Date.now()) return undefined;
      revision = row.revision;
      expiresAt = row.expiresAt;
      reapAtExpiry(slot, expiresAt);
      const metadata = JSON.parse(
        decoder.decode(await unseal(row.metadata, envelopeLabel(expiresAt, revision)))
      ) as Payload<T>;
      const files: File[] = [];
      for (const [index, descriptor] of metadata.files.entries()) {
        const encrypted = row.files[index];
        if (!encrypted || Array.from(encrypted.iv).join(".") !== descriptor.nonce)
          throw new Error("Invalid scan file");
        const file = new File([await unseal(encrypted, "image")], descriptor.name, {
          type: descriptor.type,
          lastModified: descriptor.modified,
        });
        files.push(file);
        sealedFiles.set(file, Promise.resolve(encrypted));
      }
      active();
      return { state: metadata.state, files, expiresAt };
    },
    async save(state, files) {
      active();
      const deadline = expiresAt || Date.now() + lifetime;
      const next = revision + 1;
      if (deadline <= Date.now()) throw new Error("Scan draft expired");
      const bodies: Sealed[] = [];
      const descriptors: FileDescriptor[] = [];
      for (const file of files) {
        let encrypted = sealedFiles.get(file);
        if (!encrypted) {
          encrypted = file.arrayBuffer().then((buffer) => seal(buffer, "image"));
          sealedFiles.set(file, encrypted);
          void encrypted.catch(() => sealedFiles.delete(file));
        }
        const body = await encrypted;
        bodies.push(body);
        descriptors.push({
          name: file.name,
          type: file.type,
          modified: file.lastModified,
          nonce: Array.from(body.iv).join("."),
        });
      }
      const payload: Payload<T> = { state, files: descriptors };
      const metadata = await seal(
        encoder.encode(JSON.stringify(payload)).buffer,
        envelopeLabel(deadline, next)
      );
      active();
      await transaction<void>("readwrite", (store, _result, fail) => {
        const req = store.get(slot);
        req.onsuccess = () => {
          if ((req.result?.revision ?? 0) !== revision) {
            fail(new ScanVaultConflict("Scan draft changed in another tab"));
            return;
          }
          try {
            active();
            if (deadline <= Date.now()) throw new Error("Scan draft expired");
            store.put({
              slot,
              scope,
              expiresAt: deadline,
              revision: next,
              metadata,
              files: bodies,
            } satisfies Entry);
          } catch (error) {
            fail(error);
          }
        };
      });
      expiresAt = deadline;
      reapAtExpiry(slot, expiresAt);
      revision = next;
      return deadline;
    },
    async clear() {
      await transaction<void>("readwrite", (store, _result, fail) => {
        const req = store.get(slot);
        req.onsuccess = () => {
          if (!req.result) return;
          if (req.result.revision !== revision) {
            fail(new ScanVaultConflict("Scan draft changed in another tab"));
            return;
          }
          store.delete(slot);
        };
      });
      revision = 0;
      expiresAt = 0;
    },
  };
}
