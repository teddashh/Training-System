import type { Material, MaterialTiming } from './types.ts';
import { options } from './options.ts';

export function materialUploadTypes() {
  const documents = '.pdf,.pptx,.ppt,.docx,.xlsx';
  return options.video_materials
    ? { accept: documents + ',.mp4', hint: 'PDF, PPTX, PPT, DOCX or XLSX up to 100 MB; MP4 up to 2 GB.' }
    : { accept: documents, hint: 'Upload a PDF, PPTX, PPT, DOCX or XLSX file up to 100 MB.' };
}
export const timingOptions = [
  ['always', 'Anytime'], ['before', 'Before the quiz'], ['after', 'After the quiz'], ['outside', 'Before and after the quiz'],
] as const;
export const trainingLinkOptions = [['set', 'As set on each material'], ...timingOptions] as const;
export const quizLinkOptions = [...trainingLinkOptions, ['none', 'Not shown']] as const;
export const accessOptions = [['download', 'View and download'], ['view', 'View only']] as const;
export function materialIsPdf(item: Pick<Material, 'filename' | 'kind' | 'url'>) {
  return (item.kind ?? (item.url ? 'link' : 'file')) === 'file' && /\.pdf$/i.test(item.filename);
}
export function materialIsVideo(item: Pick<Material, 'stream_url'>) { return 'stream_url' in item; }
export function organizerSelects(item: Pick<Material, 'filename' | 'kind' | 'url' | 'timing' | 'stream_url'>, hasQuiz: boolean) {
  return {access: materialIsVideo(item) || materialIsPdf(item), timing: hasQuiz || (item.timing ?? 'always') !== 'always'};
}
export function materialRow(item: Material, edit = false): {action: 'hidden' | 'locked' | 'view' | 'link' | 'text'; href?: string; reason?: string} {
  const state = item.state ?? (item.available === false ? 'later' : 'open');
  if (state === 'closed') return edit ? {action: 'locked', reason: 'Before the quiz'} : {action: 'hidden'};
  // One reason for every locked row: a quiz that was started counts until it has a result, also after leaving it.
  if (state !== 'open' || item.available === false) return {action: 'locked', reason: 'After the quiz'};
  if (materialIsVideo(item)) return {action: item.stream_url ? 'view' : 'text'};
  if (materialIsPdf(item) && item.access === 'view') return {action: item.view_url ? 'view' : 'text'};
  const href = item.kind === 'link' || (!item.kind && item.url) ? item.url : item.download_url;
  return href ? {action: 'link', href} : {action: 'text'};
}
export function lessonsMessage(state?: string) {
  return state === 'later' || state === 'during' ? 'Lessons open after the quiz.' : state === 'closed' ? 'Lessons were open before the quiz only.' : '';
}
export function showTiming(hasQuiz: boolean, timing?: MaterialTiming) {return hasQuiz || (timing ?? 'always') !== 'always';}
