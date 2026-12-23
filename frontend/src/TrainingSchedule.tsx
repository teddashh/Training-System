import { CalendarDays, MapPin } from 'lucide-react';
import { useMemo, useState } from 'react';
import type { Course } from './types';
import { Badge, Modal } from './ui';
import { SessionEditor, SessionEnrollment, sessionLabel } from './CourseSessions';
import TimeDisplay from './TimeDisplay';
import { calendarDay } from './datetime';
import { courseNow } from './sessionBoundary';
import { countLabel, t, useLocale } from './i18n';
import { calendarEvents, calendarPeriod, type CalendarView, type ScheduleScope } from './trainingCalendar';
import CalendarControls from './CalendarControls';

type Props = { courses: Course[]; scope: ScheduleScope; onSaved: () => void; go: (path: string) => void };
const sessionCount = (count: number) => countLabel(count, '{count} session', '{count} sessions');

export default function TrainingCalendar(props: Props) {
  const [open, setOpen] = useState(false);
  return <>
    <button type="button" className="btn" onClick={() => setOpen(true)}>
      <CalendarDays size={17} aria-hidden="true"/>{t('Training calendar')}
    </button>
    {open && <Schedule {...props} close={() => setOpen(false)}/>}
  </>;
}

function Schedule({ courses, scope, onSaved, go, close }: Props & { close: () => void }) {
  const locale = useLocale();
  const events = useMemo(() => calendarEvents(courses, scope), [courses, scope]);
  const now = courses.length ? courseNow(courses[0]) : Date.now();
  const today = calendarDay(now);
  const [date, setDate] = useState(() => {
    const next = events.find(event => event.end > now);
    return calendarDay(next ? Math.max(now, next.start) : events.at(-1)?.start ?? now);
  });
  const [view, setView] = useState<CalendarView>('month');
  const [selected, setSelected] = useState<number>();
  const selectedEvent = events.find(event => event.session.id === selected);
  const [limit, setLimit] = useState(20);
  const weekStart = locale === 'es' ? 1 : 0;
  const { days, events: visible } = calendarPeriod(events, date, view, weekStart, calendarDay);
  const shift = (day: Date, mode = view) => {
    setDate(day);
    setView(mode);
    setLimit(20);
  };

  return <Modal title={t('Training calendar')} onClose={close} wide className="training-calendar">
    <div className="calendar-body">
      <CalendarControls date={date} today={today} days={days} view={view} weekStart={weekStart} shift={shift} countText={sessionCount}/>
      <h3 className="calendar-summary" role="status">{visible.length ? sessionCount(visible.length) : t('No sessions in this period.')}</h3>
      {visible.slice(0, limit).map(({course, session, own}) => <article key={session.id} className="calendar-event">
        <div>
          <h4>{course.title}</h4>
          {session.title !== course.title && <p>{session.title}</p>}
          <TimeDisplay start={session.starts_at} end={session.ends_at} venueZone={session.time_zone}/>
          {session.location && <p className="session-location"><MapPin size={15} aria-hidden="true"/>{session.location}</p>}
        </div>
        <div className="calendar-action">
          {!course.published && <Badge tone="amber">{t('Draft')}</Badge>}
          <Badge tone={session.cancelled ? 'amber' : 'neutral'}>
            {own && !session.cancelled && scope !== 'manage'
              ? t(course.enrollment?.status === 'pending' ? 'Pending approval' : 'Registered') : sessionLabel(session.state)}
          </Badge>
          <button type="button" className="btn" onClick={() => setSelected(session.id)}>
            {t(scope === 'manage' ? 'Edit session' : 'View sessions')}
          </button>
        </div>
      </article>)}
      {visible.length > limit && <button className="btn" type="button" onClick={() => setLimit(limit + 20)}>{t('Show more sessions')}</button>}
    </div>
    {selectedEvent && (scope === 'manage'
      ? <SessionEditor course={selectedEvent.course} session={selectedEvent.session} onSaved={onSaved} onClose={() => setSelected(undefined)}/>
      : <SessionEnrollment course={selectedEvent.course} initialSessionId={selectedEvent.session.id}
          onClose={() => setSelected(undefined)} onSaved={onSaved}
          onReady={course => { close(); go('/courses?course=' + course.id + '&action=learn&from=my-training'); }}/>)}
  </Modal>;
}
