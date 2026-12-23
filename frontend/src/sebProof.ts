// These are the page-bound values exposed by SEB. Never store or log them.
type Security = {
  configKey?: string;
  updateKeys?: (ready: () => void) => void;
};

declare global {
  interface Window { SafeExamBrowser?: { security?: Security } }
}

const participating = /^(?:exams\/[1-9]\d*\/start|guest\/exam|attempts\/[a-f0-9-]+(?:\/heartbeat|\/questions\/[1-9]\d*\/(?:answer|attachments\/[a-f0-9-]+))?)\/$/;

const programming = /^attempts\/[a-f0-9-]+\/code\/[1-9]\d*\/(?:\?id=[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})?$/;

export async function browserProof(path: string, security?: Security, timeout = 3000) {
  if (!security || !(participating.test(path) || programming.test(path))) return;
  try {
    if (security.updateKeys) {
      // A single-page navigation changes the document URL. Request a fresh value
      // before every operation and ignore late callbacks on unsupported clients.
      const ready = await new Promise<boolean>(resolve => {
        const timer = setTimeout(() => resolve(false), timeout);
        const finish = (ok: boolean) => { clearTimeout(timer); resolve(ok); };
        try { security.updateKeys!(() => finish(true)); }
        catch { finish(false); }
      });
      if (!ready) return;
    }
    const value = security.configKey;
    return value && /^[0-9a-f]{64}$/i.test(value) ? value : undefined;
  } catch {
    // Older clients may still add the official HTTP header themselves.
    return;
  }
}
