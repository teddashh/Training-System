import type { qualificationLabels } from './courseProgress';
export type Person = {id:number; name:string; job_title:string; department:string; active:boolean};
export type Level = {id:number; name:string; position:number; revision:number};
export type Cohort = {id:number; name:string; level:Level; supervisor:Person|null; size:number; capacity:number; revision:number};
export type Structure = {levels:Level[]; cohorts:Cohort[]};
export type Profile = {
  person:Person; revision:number; supervisor:Person|null; level:Level|null; bio:string; goals:string; expertise:string; office_hours:string;
  cohorts: Pick<Cohort,'id'|'name'|'level'|'supervisor'>[];
};
export type LearningEvent = {
  kind:'session'|'teaching'|'exam'|'due'; title:string; detail?:string; starts_at:string; ends_at:string|null; time_zone?:string;
};
export type Records = {
  person:Person;
  courses: {id:number; title:string; progress:number|null; attendance:string; completed_at:string|null; score:number|null;
    grade:string|null; qualification?:keyof typeof qualificationLabels; instructor?:{name:string; bio:string; expertise:string; office_hours:string}}[];
  exams: {exam_id:number; title:string; number:number; score:number; passed:boolean|null; graded_at:string|null; submitted_at:string|null}[];
  calendar: LearningEvent[];
};
