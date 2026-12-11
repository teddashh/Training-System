import { useEffect, useState } from "react";
import { api } from "./api";
import QuizRules from "./QuizRules";
import RetryPolicy from "./RetryPolicy";
import type { Assessment, Exam } from "./types";

// One quiz can belong to several courses on a page. Blocks that ask at the same moment share one read;
// nothing is kept once it arrives, so the next visit reads the rules again.
const pending = new Map<number, Promise<Exam>>();

function rules(id: number) {
  let request = pending.get(id);
  if (!request) {
    request = api<Exam>(`exams/${id}/`).finally(() => { pending.delete(id); });
    pending.set(id, request);
  }
  return request;
}

export default function AssessmentRules({ exam }: { exam: Assessment }) {
  const [result, setResult] = useState<Exam | null>(null);
  useEffect(() => {
    let active = true;
    rules(exam.id).then(value => { if (active) setResult(value); }, () => {});
    return () => { active = false; };
  }, [exam.id]);
  const shown = result?.id === exam.id ? result : null;
  return <><QuizRules style={shown?.style ?? exam.style} timed={!!shown && (shown.duration_minutes > 0 || !!shown.ends_at)} />{shown && <RetryPolicy value={shown}/>}</>;
}
