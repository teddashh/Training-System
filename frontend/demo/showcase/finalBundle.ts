import type finals from './finals.json';

type Paper = (typeof finals)[keyof typeof finals];

/** One source for the gallery's native exam and the separate instructor download. */
export function finalBundle(paper: Paper, translate = (key:string) => key) {
  return {
    format:'exam-bundle/1',
    exam:{
      title:translate(paper.title), style:'standard', audience:'course',
      description:translate('Select the best action for each situation. Five questions worth 20 points each. Review your responses before submitting. The 10-minute clock continues if you leave.'),
      max_attempts:2, pass_score:80, duration_minutes:10,
      allow_skip:true, allow_response_review:true, shuffle_options:true, shuffle_questions:true,
    } as const,
    questions:paper.questions.map((q,position) => ({
      position, type:'single' as const, description:translate(q.prompt), options:q.choices.map(translate),
      solution:[q.answer], explanation:translate(q.explanation), points:20,
    })),
  };
}
