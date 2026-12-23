import type { CourseSession } from './types';

export type TeachingRole = 'instructor' | 'assistant';
export type TeachingSubject = {id: number; title: string; plan: string};
export type TeachingMember = {user: number; name: string; active: boolean; role: TeachingRole; subjects: number[]};
export type TeachingTeam = {revision: number; subjects: TeachingSubject[]; members: TeachingMember[]};
export type TeachingDuty = {
  id: number; title: string; revision: number; role: TeachingRole;
  subjects: TeachingSubject[]; sessions: CourseSession[];
};
