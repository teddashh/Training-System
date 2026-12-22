import { createRequire } from 'node:module';
import type JSZipType from '../../vendor/scormly/node_modules/jszip';
import type { Page } from '@playwright/test';
import type { Block } from '../../vendor/scormly/src/types/course';

// Resolve the package in the workspace which owns it.
const fromStudio = createRequire(new URL('../../vendor/scormly/package.json', import.meta.url));
export const JSZip: typeof JSZipType = fromStudio('jszip');

// Import the same editable ZIP an author receives from a colleague. Keeping the
// data exhaustive means a new block type needs a publishable example here.
const image = { src: 'assets/images/tag.png', alt: 'Orange quarantine tag' };
const reference = { src: 'assets/images/clear.png', alt: 'Green release tag' };
const record = { id: 'record', title: 'Record', html: '<p>Record the lot code.</p>' };
const verify = { id: 'verify', title: 'Verify', html: '<p>Check the signed release.</p>' };
const rows = [record, verify];
const entries = [
  { id: 'hold', title: 'Hold', text: 'Keep the lot separate.' },
  { id: 'release', title: 'Release', text: 'Move the approved lot.' },
];
export const embedded = 'https://example.test/tag-guide';
export const attachment = 'Lot 5472: pending inspection';
export const examples = {
  heading: { level: 2, text: 'Inspect a delivery' },
  paragraph: { html: '<p>Check the <strong>packing list</strong>.</p>' },
  list: { ordered: true, items: ['Identify the batch', 'Read the tag'] },
  note: { variant: 'warning', text: 'Never remove a hold.' },
  image,
  gallery: { images: [image, reference], layout: 'carousel' },
  audio: { src: 'assets/audio/dock.wav', transcript: 'Quiet at the dock.' },
  video: { src: 'assets/video/tag.webm', transcript: 'A tag changes color.', requireWatch: true,
    captions: 'assets/captions/tag.vtt' },
  embed: { url: embedded, title: 'Tag guide' },
  code: { code: 'lot = 5472' },
  table: { header: true, rows: [['Lot', 'Pallets'], ['5472', '3']] },
  quote: { text: 'Check twice before release.', author: 'Shift lead' },
  divider: { style: 'label', label: 'Review the process' },
  courseOutline: { title: 'Lesson index', numbered: true },
  tabs: { tabs: rows },
  accordion: { items: rows },
  flashcards: { cards: [{ id: 'card', front: 'Tag is missing', back: 'Ask the shift lead.' }] },
  scenario: {
    characterName: 'Lee', characterImages: {}, startNodeId: 'question',
    nodes: [
      { id: 'question', text: 'Can I move this lot?', emotion: 'neutral',
        choices: [{ id: 'stop', text: 'Check the tag first', nextNodeId: 'answer' }] },
      { id: 'answer', text: 'I will wait here.', emotion: 'happy', choices: [] },
    ],
  },
  hotspot: { ...image, hotspots: [{ id: 'lot', title: 'Lot number', text: 'Match the invoice.', x: 50, y: 50 }] },
  timeline: { layout: 'stepper', items: entries.map((item, i) => ({ ...item, label: 'Day ' + (i + 1) })) },
  imageText: { ...image, layout: 'left', html: '<p>The lot is on hold.</p>' },
  attachment: { title: 'Inspection record', files: [{ id: 'log', src: 'assets/files/log.txt', name: 'log.txt' }] },
  columns: { style: 'lines', columns: rows },
  process: { layout: 'flow', steps: entries },
  steps: { layout: 'slides', steps: rows },
  comparison: { columns: [
    { id: 'ok', title: 'Approved', tone: 'pro', items: ['Signed release'] },
    { id: 'no', title: 'Unapproved', tone: 'con', items: ['Unsigned release'] },
  ] },
  cards: { items: [{ ...record, badge: 'Receiving' }, { ...verify, badge: 'Quality' }] },
  beforeAfter: { before: image.src, beforeAlt: image.alt, beforeLabel: 'Pending',
    after: reference.src, afterAlt: reference.alt, afterLabel: 'Cleared' },
  reflection: { prompt: 'What will you record?', sample: 'Record the lot and timestamp.' },
  quiz: { questions: [
    { id: 'check', type: 'single', prompt: 'Who signs the release?',
      feedbackCorrect: 'Signature confirmed.', feedbackIncorrect: 'Ask the inspector.',
      options: [{ id: 'qa', text: 'Inspector', correct: true }, { id: 'vendor', text: 'Vendor', correct: false }] },
    { id: 'record-data', type: 'multiple', prompt: 'Select both required fields.',
      options: [
        { id: 'batch', text: 'Lot ID', correct: true }, { id: 'time', text: 'Timestamp', correct: true },
        { id: 'price', text: 'Price', correct: false },
      ] },
    { id: 'stations', type: 'matching', prompt: 'Match each station to its task.',
      pairs: [{ id: 'dock', left: 'Dock', right: 'Receive' }, { id: 'lab', left: 'Lab', right: 'Test' }] },
    { id: 'order', type: 'sequence', prompt: 'Put the steps in order.',
      items: [{ id: 'verify', text: 'Verify status' }, { id: 'move', text: 'Move goods' }] },
    { id: 'write', type: 'fillBlanks', prompt: 'Where do you record the inspection?',
      mode: 'type', text: 'Write it in the [log].' },
  ], passingScore: 100, showAnswers: true, requireCorrect: true },
  ordering: { mode: 'categories', prompt: 'Sort the tags', passingScore: 100, requireCorrect: true,
    items: [{ id: 'orange', text: 'Orange', categoryId: 'held' }, { id: 'green', text: 'Green', categoryId: 'ready' }],
    categories: [{ id: 'held', title: 'Held' }, { id: 'ready', title: 'Ready' }] },
  fillBlanks: { mode: 'type', text: 'Write the [lot] code.', passingScore: 100, requireCorrect: true },
  continue: { label: 'Finish inspection', mode: 'restricted' },
} satisfies { [T in Block['type']]: Extract<Block, { type: T }>['data'] };

export async function inspectionProject(page: Page, title: string) {
  const zip = new JSZip();
  const blocks = Object.entries(examples).map(([type, data]) => ({ id: 'dock-' + type, type, data, settings: {} }));
  zip.file('project.json', JSON.stringify({
    id: 'dock', title, description: 'Inspect a delivery and document the result.', theme: 'company',
    settings: { navigation: 'linear', completion: 'quiz', passingScore: 100, scored: true, contentLanguage: 'en' },
    units: [{ id: 'unit', title: 'Receiving' }],
    lessons: [
      { id: 'first', title: 'Dock inspection', unitId: 'unit', status: 'published', blocks },
      { id: 'last', title: 'Complete the handover', unitId: 'unit', status: 'published',
        blocks: [{ id: 'receipt', type: 'paragraph', data: { html: '<p>File the signed record.</p>' }, settings: {} }] },
    ],
  }));
  zip.file('user-instructions.md', 'Use the current tag colors.');
  zip.file('assets/files/log.txt', attachment);
  zip.file('assets/captions/tag.vtt', 'WEBVTT\n\n00:00.000 --> 00:00.300\nHold\n\n');
  // A short, silent PCM clip and a real VP8 video keep media checks offline.
  const audio = Buffer.alloc(844, 128);
  audio.write('RIFF');
  audio.writeUInt32LE(audio.length - 8, 4);
  audio.write('WAVEfmt ', 8);
  audio.writeUInt32LE(16, 16);
  audio.writeUInt16LE(1, 20); // PCM
  audio.writeUInt16LE(1, 22); // mono
  audio.writeUInt32LE(8000, 24); // 8 kHz
  audio.writeUInt32LE(8000, 28);
  audio.writeUInt16LE(1, 32);
  audio.writeUInt16LE(8, 34);
  audio.write('data', 36);
  audio.writeUInt32LE(audio.length - 44, 40);
  zip.file('assets/audio/dock.wav', audio);
  const media = await page.evaluate(async () => {
    const canvas = document.createElement('canvas');
    canvas.width = 96;
    canvas.height = 64;
    const ctx = canvas.getContext('2d')!;
    const stream = canvas.captureStream(10);
    const recorder = new MediaRecorder(stream, { mimeType: 'video/webm;codecs=vp8' });
    const video = new Promise<Blob>(resolve => { recorder.ondataavailable = event => resolve(event.data); });
    recorder.start();
    const images = [];
    for (const color of ['orange', 'green']) {
      ctx.fillStyle = color;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      images.push(canvas.toDataURL().split(',')[1]);
      await new Promise(resolve => setTimeout(resolve, 250));
    }
    recorder.stop();
    const bytes = await (await video).arrayBuffer();
    stream.getTracks().forEach(track => track.stop());
    return { images, video: Array.from(new Uint8Array(bytes)) };
  });
  zip.file(image.src, media.images[0], { base64: true });
  zip.file(reference.src, media.images[1], { base64: true });
  zip.file('assets/video/tag.webm', Buffer.from(media.video));
  return { name: 'inspection.zip', mimeType: 'application/zip', buffer: await zip.generateAsync({ type: 'nodebuffer' }) };
}
