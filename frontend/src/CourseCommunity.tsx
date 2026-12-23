import { useLayoutEffect, useRef, useState } from "react";
import { api } from "./api";
import { countLabel, t, useLocale } from "./i18n";
import type { Course } from "./types";
import { Badge, ErrorBox, Modal } from "./ui";

interface Entry {
  id: number;
  subject: string;
  body: string;
  author: string | null;
  created_at: string;
  hidden: boolean;
}
interface Post extends Entry { anonymous: boolean; replies: number }
interface Notice extends Entry { course: number; course_title: string; session: string; read: boolean }
interface Forum {
  manage: boolean;
  modules: {id: string; title: string}[];
  thread: Post | null;
  items: Post[];
  next: number | null;
}
interface Announcements {
  manage?: boolean;
  can_email?: boolean;
  sessions?: {id: number; title: string}[];
  unread?: number;
  items: Notice[];
  next: number | null;
}

type Area = 'discussion' | 'announcements' | 'inbox';

export default function CourseCommunity({ course, onClose, inboxRevision }: { course?: Course; onClose: () => void; inboxRevision?: string }) {
  const locale = useLocale();
  const [area, setArea] = useState<Area>(course ? 'discussion' : 'inbox');
  const [section, setSection] = useState("");
  const [thread, setThread] = useState<number>();
  const [unread, setUnread] = useState(false);
  const [forum, setForum] = useState<Forum>();
  const [notices, setNotices] = useState<Announcements>();
  const [withdraw, setWithdraw] = useState<number>();
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const revision = useRef(0);
  const publication = useRef("");
  const busy = saving || loading;
  const cursor = forum?.next ?? notices?.next;
  const courseId = course?.id;

  async function load(before?: number) {
    const ticket = ++revision.current;
    setLoading(true);
    setError("");
    const query = new URLSearchParams();
    if (before) query.set('before', String(before));
    try {
      if (area === 'discussion') {
        query.set("module", section);
        if (thread) query.set("thread", String(thread));
        const data = await api<Forum>(`courses/${courseId}/discussion/?${query}`, "GET", undefined, 20000);
        if (ticket === revision.current)
          setForum(prev => before && prev ? {...data, items: [...prev.items, ...data.items]} : data);
      } else {
        if (unread) query.set("unread", "1");
        const data = area === 'inbox'
          ? await api<Announcements>(`courses/inbox/?${query}`, "GET", undefined, 20000)
          : await api<Announcements>(`courses/${courseId}/announcements/?${query}`, "GET", undefined, 20000);
        if (ticket === revision.current)
          setNotices(prev => before && prev ? {...data, items: [...prev.items, ...data.items]} : data);
      }
    } catch (reason) {
      if (ticket === revision.current) {
        setForum(undefined);
        setNotices(undefined);
        setError((reason as Error).message);
      }
    } finally {
      if (ticket === revision.current) setLoading(false);
    }
  }
  // Clear the previous topic before the browser can edit its form under
  // another heading. A response from an older selection cannot replace it.
  useLayoutEffect(() => {
    setFeedback(""); setForum(undefined); setNotices(undefined); setWithdraw(undefined);
    void load();
    return () => { revision.current++; };
  }, [courseId, area, section, thread, unread]);

  const lastRevision = useRef(inboxRevision);
  useLayoutEffect(() => {
    if (area !== 'inbox' || busy || !inboxRevision || lastRevision.current === inboxRevision) return;
    const previous = lastRevision.current;
    lastRevision.current = inboxRevision;
    if (previous) void load();
  }, [area, busy, inboxRevision]);

  async function save(write: () => Promise<void | "navigate">) {
    setSaving(true); setError(""); setFeedback("");
    try {
      if (await write() !== "navigate") await load();
    } catch (reason) {
      setError((reason as Error).message);
    } finally { setSaving(false); }
  }
  function author(entry: Entry) {
    return <p className="muted"><span>{entry.author ?? t("Anonymous")}</span> · <time dateTime={entry.created_at}>
      {new Date(entry.created_at).toLocaleString(locale)}
    </time></p>;
  }
  function postCard(post: Post) {
    return <article key={post.id} className="enrollment-note">
      {thread ? <strong>{post.subject}</strong> :
        <button type="button" className="text-btn preserve-lines" disabled={busy}
          onClick={() => setThread(post.id)}>{post.subject}</button>}
      {author(post)}
      <p>{post.body}</p>
      <div className="heading-actions">
        {!thread && <small>{countLabel(post.replies, "{count} reply", "{count} replies")}</small>}
        {post.hidden && <Badge tone="amber">{t("Hidden")}</Badge>}
        {forum?.manage && <button type="button" className="btn small" disabled={busy}
          onClick={() => save(async () => {
            await api(`courses/${courseId}/discussion/`, "POST", {action: "moderate", id: post.id, hidden: !post.hidden}, 20000);
          })}>{post.hidden ? t("Restore") : t("Hide")}</button>}
      </div>
    </article>;
  }
  function noticeCard(item: Notice) {
    return <article key={item.id} className="enrollment-note">
      <strong>{item.subject}</strong>
      <p>{[item.course_title, item.session].filter(Boolean).join(" · ")}</p>
      {author(item)}
      <p>{item.body}</p>
      <div className="heading-actions">
        {item.hidden ? <Badge tone="amber">{t("Withdrawn")}</Badge>
          : notices?.manage ? withdraw === item.id ? <>
            <button className="btn" disabled={busy} onClick={() => setWithdraw(undefined)}>{t("Cancel")}</button>
            <button className="btn danger" disabled={busy} onClick={() => save(async () => {
              await api(`courses/${courseId}/announcements/`, "POST", {action: "withdraw", id: item.id}, 20000);
              setWithdraw(undefined);
            })}>{t("Confirm withdrawal")}</button>
          </> : <button className="btn small" disabled={busy} onClick={() => setWithdraw(item.id)}>{t("Withdraw")}</button>
          : <>
            {!item.read && <Badge tone="teal">{t("Unread")}</Badge>}
            <button className="btn small" disabled={busy} onClick={() => save(async () => {
              await api("courses/inbox/", "POST", {id: item.id, read: !item.read}, 20000);
            })}>{item.read ? t("Mark as unread") : t("Mark as read")}</button>
          </>}
      </div>
    </article>;
  }

  const publishing = area === 'announcements';
  const openThread = forum?.thread;
  const composer = forum ? openThread?.id === thread && !openThread?.hidden : publishing && notices?.manage;
  return <Modal title={course ? t("Course community") : t("Inbox")} onClose={onClose} closeDisabled={saving} wide>
    <div className="modal-form" aria-busy={busy}>
      {course && <>
        <strong className="preserve-lines">{course.title}</strong>
        <div className="tabs">
          <button disabled={busy} aria-pressed={!publishing} className={publishing ? '' : 'active'}
            onClick={() => setArea('discussion')}>{t("Discussion")}</button>
          <button disabled={busy} aria-pressed={publishing} className={publishing ? 'active' : ''}
            onClick={() => setArea('announcements')}>{t("Announcements")}</button>
        </div>
      </>}
      <div className="heading-actions">
        {area === 'inbox' && <>
          <strong>{t("{count} unread", {count: notices?.unread ?? 0})}</strong>
          <label className="checkbox-label"><input type="checkbox" disabled={busy} checked={unread}
            onChange={event => setUnread(event.target.checked)} />{t("Unread only")}</label>
        </>}
        {area === 'discussion' && (thread || section) && <button className="btn" disabled={busy}
          onClick={() => thread ? setThread(undefined) : setSection("")}>
          {thread ? t("Back to topics") : t("Course discussion")}
        </button>}
        <button className="btn" disabled={busy} onClick={() => load()}>{t("Refresh")}</button>
      </div>
      <ErrorBox message={error} />
      {feedback && <p role="status">{feedback}</p>}
      {!!forum?.modules.length && !thread && <label>{t("Discussion area")}
        <select disabled={busy} value={section} onChange={e => setSection(e.target.value)}>
          <option value="">{t("Course discussion")}</option>
          {forum.modules.map((module, index) => <option value={module.id} key={module.id}>
            {module.title || t("Section {number}", {number: index + 1})}
          </option>)}
        </select>
      </label>}
      {openThread && postCard(openThread)}
      {composer && <form key={area + section + thread} className="form-grid" onChange={() => {publication.current = "";}}
        onSubmit={event => {
          event.preventDefault();
          const form = event.currentTarget;
          const data = new FormData(form);
          const body = data.get("body"), subject = data.get("subject");
          void save(async () => {
            if (publishing) {
              publication.current ||= crypto.randomUUID();
              const result = await api<{count: number; queued: number}>(`courses/${courseId}/announcements/`, "POST", {
                action: 'publish', subject, body, request_id: publication.current,
                session: Number(data.get('session')) || null, email: data.has('email'),
              }, 45000);
              publication.current = "";
              form.reset();
              setFeedback(t("Published to {count} participants. Queued {queued} emails.", result));
            } else {
              const post = await api<Post>(`courses/${courseId}/discussion/`, "POST", {
                body, anonymous: data.has('anonymous'),
                ...(thread ? {action: 'reply', parent: thread} : {action: 'post', subject, module: section}),
              }, 20000);
              form.reset();
              if (!thread) { setThread(post.id); return "navigate"; }
            }
          });
        }}>
        {publishing && <label className="span-2">{t("Audience")}
          <select name="session" disabled={busy}>
            <option value="">{t("All approved participants")}</option>
            {notices?.sessions?.map(session => <option key={session.id} value={session.id}>{session.title}</option>)}
          </select>
        </label>}
        {!openThread && <label className="span-2">{t("Subject")}
          <input name="subject" required maxLength={160} disabled={busy} />
        </label>}
        <label className="span-2">{t("Message")}
          <textarea name="body" rows={3} required maxLength={5000} disabled={busy} />
        </label>
        <div className="heading-actions span-2">
          {publishing ? notices?.can_email && <label className="checkbox-label">
            <input name="email" type="checkbox" disabled={busy} />{t("Also send by email")}
          </label> : <label className="checkbox-label">
            <input name="anonymous" type="checkbox" disabled={busy} />{t("Post anonymously")}
          </label>}
          <button className="btn primary" disabled={busy}>
            {publishing ? t("Publish announcement") : thread ? t("Post reply") : t("Post topic")}
          </button>
        </div>
        {!publishing && <small className="span-2">{t("Anonymous posts hide your name in this discussion. The system keeps an audit record.")}</small>}
      </form>}
      {forum?.items.map(postCard)}
      {notices?.items.map(noticeCard)}
      {loading && <p role="status">{t("Loading…")}</p>}
      {!loading && !thread && (forum?.items.length === 0 || notices?.items.length === 0) &&
        <p className="muted">{forum ? t("No topics yet.") : t("No announcements.")}</p>}
      {cursor && <button disabled={busy} className="btn" onClick={() => load(cursor)}>{t("Load more")}</button>}
    </div>
  </Modal>;
}
