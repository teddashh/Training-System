import TimeDisplay from './TimeDisplay';
import {t, useLocale} from './i18n';
export default function ExamSchedule({exam}: {exam: {starts_at?: string | null; ends_at?: string | null}}) {
  const locale = useLocale();
  return <div className="exam-schedule">
    <p className="muted">{exam.starts_at ? <>{t('Exam opens at')}<TimeDisplay start={exam.starts_at}/></> : t('No opening date set')}</p>
    {exam.ends_at && <p className="muted">{t('Exam closes at')}<TimeDisplay start={exam.ends_at}/></p>}
  </div>;
}
