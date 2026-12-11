// No browser or transport dependencies: the page supplies requests, probing and waits.
export type VideoFile = {name: string; size: number; slice: (start: number, end: number) => Blob};
export type UploadedMaterial = {id: number; filename: string; size: number};
export type UploadReply<T> = {status: number; body: T; message?: string; retryAfter?: string | null};
type OffsetBody = {offset?: number; detail?: string};
export type VideoUploadRequests<T extends UploadedMaterial> = {
  playable: (file: VideoFile, signal: AbortSignal) => Promise<boolean>;
  list: (signal: AbortSignal) => Promise<T[]>;
  start: (file: VideoFile, signal: AbortSignal) => Promise<UploadReply<OffsetBody & {upload?: string; part_size?: number}>>;
  part: (upload: string, offset: number, part: Blob, signal: AbortSignal) => Promise<UploadReply<OffsetBody>>;
  finish: (upload: string, fields: Record<string, string>, signal: AbortSignal) => Promise<UploadReply<T & OffsetBody>>;
  cancel: (upload: string) => Promise<unknown>;
  wait: (milliseconds: number, signal: AbortSignal) => Promise<void>;
  now?: () => number;
};
export const UPLOAD_FAILED = 'The upload did not finish. Try again.';
export const VIDEO_UNPLAYABLE = 'This video cannot be played in this browser. Convert it to MP4 (H.264) and upload it again.';
export const MATERIAL_VIDEO_MAX_BYTES = 2000 * 1024 * 1024;
export class UploadCancelled extends Error {}
class UploadRejected extends Error {}

export function retryDelay(failures: number, retryAfter?: string | null, now = Date.now()) {
  const growing = 1000 * 2 ** (failures - 1);
  if (!retryAfter) return growing;
  const seconds = Number(retryAfter);
  const requested = Number.isFinite(seconds) ? seconds * 1000 : Date.parse(retryAfter) - now;
  return Number.isFinite(requested) ? Math.max(growing, requested) : growing;
}

/** Retains a token and authoritative offset across failed presses for the same File object. */
export function materialVideoUpload<T extends UploadedMaterial>(requests: VideoUploadRequests<T>) {
  let session: {file: VideoFile; upload: string; offset: number; partSize: number; before: Set<number>} | undefined;
  let controller: AbortController | undefined, running = false, checked: VideoFile | undefined;
  const failed = () => new Error(UPLOAD_FAILED);
  const validOffset = (offset: unknown, size: number): offset is number => Number.isInteger(offset) && Number(offset) >= 0 && Number(offset) <= size;
  async function discard() {
    const previous = session;
    session = undefined;
    if (previous) { try { await requests.cancel(previous.upload); } catch { /* Best effort, including on page exit. */ } }
  }
  async function cancel() { controller?.abort(); await discard(); }
  function refuse(reply: UploadReply<unknown>): never {
    // Release the token immediately; a slow or failed cancellation must not delay the sentence.
    void discard();
    throw new UploadRejected(reply.message || UPLOAD_FAILED);
  }
  return {
    cancel,
    async run(file: VideoFile, fields: Record<string, string>, progress: (percent: number) => void): Promise<T> {
      if (running) throw failed();
      if (file.size <= 0 || file.size > MATERIAL_VIDEO_MAX_BYTES) throw new UploadRejected('Upload an MP4 file up to 2 GB.');
      running = true;
      const current = new AbortController(); controller = current;
      const signal = current.signal;
      const guard = () => { if (signal.aborted) throw new UploadCancelled(); };
      try {
        progress(0);
        if (session && session.file !== file) {
          const old = session; session = undefined;
          try { await requests.cancel(old.upload); } catch { /* Expiry also clears abandoned uploads. */ }
          guard();
        }
        if (checked !== file) {
          const playable = await requests.playable(file, signal); guard();
          if (!playable) throw new Error(VIDEO_UNPLAYABLE);
          checked = file;
        }
        while (true) {
          if (!session) {
            const before = new Set((await requests.list(signal)).map(row => row.id)); guard();
            const started = await requests.start(file, signal);
            if (started.status !== 201) throw new UploadRejected(started.message || UPLOAD_FAILED);
            if (signal.aborted) {
              if (started.body.upload) void requests.cancel(started.body.upload).catch(() => {});
              guard();
            }
            if (!started.body.upload || !Number.isInteger(started.body.part_size) || started.body.part_size! <= 0 || !validOffset(started.body.offset, file.size)) {
              throw new UploadRejected(started.message || UPLOAD_FAILED);
            }
            session = {file, upload: started.body.upload, offset: started.body.offset, partSize: started.body.part_size!, before};
          }
          const state = session;
          progress(Math.floor(state.offset / file.size * 100));
          let failures = 0;
          while (state.offset < file.size) {
            guard();
            let reply: UploadReply<OffsetBody>;
            const end = Math.min(file.size, state.offset + state.partSize);
            try { reply = await requests.part(state.upload, state.offset, file.slice(state.offset, end), signal); }
            catch { guard(); reply = {status: 0, body: {}}; }
            guard();
            if (reply.status === 200 || reply.status === 409) {
              if (!validOffset(reply.body.offset, file.size)) throw failed();
              if (reply.status === 200 && reply.body.offset !== end) throw failed();
              state.offset = reply.body.offset;
              failures = 0;
              progress(Math.floor(state.offset / file.size * 100));
              continue;
            }
            if (reply.status >= 400 && reply.status < 500 && reply.status !== 429) refuse(reply);
            if (reply.status !== 0 && reply.status !== 429 && reply.status < 500) throw new UploadRejected(reply.message || UPLOAD_FAILED);
            if (++failures >= 5) throw new UploadRejected(reply.message || UPLOAD_FAILED);
            await requests.wait(retryDelay(failures, reply.status === 429 ? reply.retryAfter : undefined, requests.now?.()), signal);
          }
          guard();
          let finish: UploadReply<T & OffsetBody> | undefined;
          try { finish = await requests.finish(state.upload, fields, signal); }
          catch { guard(); /* A committed create may have lost its answer. Reconcile before any resend. */ }
          guard();
          if (finish?.status === 201) { session = undefined; progress(100); return finish.body; }
          // Only missing bytes send the sequence back to the parts: a 409 that reports the whole file would repeat without end.
          if (finish?.status === 409 && validOffset(finish.body.offset, file.size) && finish.body.offset < file.size) { state.offset = finish.body.offset; continue; }
          if (finish && finish.status >= 400 && finish.status < 500 && ![409, 429].includes(finish.status)) refuse(finish);
          if (!finish || finish.status === 429 || finish.status >= 500) {
            const rows = await requests.list(signal); guard();
            const added = rows.find(row => !state.before.has(row.id) && row.filename === file.name && row.size === file.size);
            if (added) { session = undefined; progress(100); return added; }
          }
          throw new UploadRejected(finish?.message || UPLOAD_FAILED);
        }
      } catch (error) {
        if (signal.aborted) throw new UploadCancelled();
        if (error instanceof UploadRejected) throw error;
        // Request failures never expose transport details in the form.
        throw error instanceof Error && [UPLOAD_FAILED, VIDEO_UNPLAYABLE].includes(error.message) ? error : failed();
      } finally { if (controller === current) controller = undefined; running = false; }
    },
  };
}
