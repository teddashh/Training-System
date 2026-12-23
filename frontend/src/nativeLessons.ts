import type { Material } from './types.ts';

export type Marker = {at:number; title:string; question?:string; choices?:string[]; answer?:number};
export type LessonContent = {
  title:string; module:string; body:string; section:string; video:number|null; resources:number[];
  exam:number|null; published:boolean; markers:Marker[];
};
export type Study = {
  answers:Record<string, {attempts:number; correct:boolean}>;
  completed:boolean; position_ms:number; finished_video:boolean;
};
export type NativeLesson = LessonContent & Study & {id:number; revision:number; video_locked:boolean};
export type LessonOutline = {
  lessons:NativeLesson[]; materials:Material[]; sections:{id:string; title:string; end:number}[]; can_report:boolean;
};
export type ActivityRow = {
  user:number; person:string; sessions:number; watched_ms:number; last_seen:string|null;
  completed_at:string|null; answers:Study['answers'];
};
export type Watch = {started_at:string; updated_at:string; position_ms:number; duration_ms:number; watched_ms:number};

const sample=[{at:0,title:'Introduction'},{at:2,title:'Practice',question:'1 + 1 = ?',choices:['2','3'],answer:0}];
export const chapterTemplate='data:application/json;charset=utf-8,'+encodeURIComponent(JSON.stringify(sample,null,2));
