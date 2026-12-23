import type {Question} from './types';

export const languageNames = {python:'Python', c:'C', cpp:'C++', java:'Java', bash:'Bash', r:'R', scilab:'Scilab'};
type Language = keyof typeof languageNames;
export type ProgramTest = {
  kind: 'stdin' | 'assertion' | 'custom';
  stdin?: string;
  expected?: string;
  harness?: string;
  weight?: number;
};
export type Program = {
  language: Language;
  starter_code?: string;
  time_ms?: number;
  memory_kib?: number;
  tests: ProgramTest[];
};
export type PublicProgram = Pick<Program, 'language' | 'starter_code'>;
export type CodeCase = {
  status: 'passed' | 'wrong_answer' | 'compile_error' | 'runtime_error' | 'time_limit' | 'memory_limit' | 'output_limit';
  weight: number;
};
export type CodeRun = {
  id: string;
  status: 'queued' | 'running' | 'done' | 'failed';
  result?: {passed:boolean; earned:number; possible:number; cases:CodeCase[]};
};

// The session is authoritative. Missing or invalid capabilities fail closed.
export let languages: Language[] = [];
export function configureProgramming(value: unknown) {
  languages = Array.isArray(value) ? [...new Set(value.filter((name):name is Language =>
    typeof name === 'string' && Object.hasOwn(languageNames,name)))] : [];
}

export function newProgram(): Program {
  return {language:languages[0] ?? 'python', starter_code:'', time_ms:2000, memory_kib:131072,
    tests:[{kind:'stdin', stdin:'', expected:'', weight:1}]};
}

export function changeTest(test: ProgramTest, kind: ProgramTest['kind']): ProgramTest {
  const base = {kind, stdin:test.stdin ?? '', weight:test.weight ?? 1};
  if (kind === 'assertion') return {...base, harness:''};
  return {...base, expected:test.expected ?? '', ...(kind === 'custom' ? {harness:''} : {})};
}

export function publicProgram(question: Pick<Question,'program'|'solution'>): PublicProgram | undefined {
  const spec = question.program || question.solution?.[0];
  if (spec && typeof spec === 'object') return {language:spec.language, starter_code:spec.starter_code};
}

export function programSource(value: unknown): value is string {
  return typeof value === 'string' && !!value.trim() && value.length <= 20000 && !value.includes('\0') &&
    new TextEncoder().encode(value).length <= 65536;
}
