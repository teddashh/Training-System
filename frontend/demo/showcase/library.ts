import messages from '../messages.json' with {type: 'json'};
import type { Locale } from '../../src/localeResolution.ts';

export type Copy = Record<Locale, string>;
export const tr = (en: string, zh: string, es: string): Copy => ({ en, 'zh-TW': zh, es });

export const library = {
  'handover': {
    slug: 'handover', cover: 'scene-site-warehouse',
    title: messages['The missing twelve'],
    role: tr('Shift lead', '製造現場・交班領班', 'Responsable de turno'),
    summary: messages['The dashboard says 120. Only 108 are on the cart. Reconcile the lot before the truck leaves.'],
  },
  'payments': {
    slug: 'payments', cover: 'scene-tech-phishing',
    title: messages["The 4 p.m. wire"],
    role: tr("Accounts payable", "財務・應付帳款", "Cuentas por pagar"),
    summary: messages["A familiar supplier wants new bank details on file today. Decide whom you can trust before the cutoff."],
  },
  'ai': {
    slug: 'ai', cover: 'scene-tech-dashboard',
    title: messages["Did we promise delivery?"],
    role: tr("Customer operations", "客服・AI 校稿", "Atención al cliente"),
    summary: messages["Compare a sales draft with the production record. Catch a promise that nobody approved."],
  },
  'digital-tools': {
    slug: 'digital-tools', cover: 'scene-office-video-call',
    title: messages["Four copies, one deadline"],
    role: tr("Project coordinator", "專案協作・文件管理", "Coordinación de proyecto"),
    summary: messages["Rescue a proposal after four reviewers email conflicting edits. Recover one missing section without losing new work."],
  },
};

export const catalogue = Object.values(library);
