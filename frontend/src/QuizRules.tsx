import { t } from './i18n';
import { quizRuleLines } from './examStyle';
import type { ExamStyle } from './types';
export default function QuizRules({timed, style}: {timed: boolean; style?: ExamStyle}) {
  return <ul className="notice quiz-rules">
    {quizRuleLines(timed, style).map(line => <li key={line}>{t(line)}</li>)}
  </ul>;
}
