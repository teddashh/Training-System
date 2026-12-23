/** Deployment identity; future runtime organization/logo overrides belong here. */
import {configureProgramming} from './programming';
import data from '@brand/brand.json';
import logo from '@brand/logo.svg';
import horizontalLogo from '@brand/logo-horizontal.svg';
import { applyOptions, type OptionValues } from './options';
export const brand = { ...data, logo, horizontalLogo, customized: false, uploadedLogo: false };

export type Organization = { name: string; title: string; logo_url: string | null };
export type SessionSettings = { organization?: Organization; sign_in?: { entra: boolean; google: boolean; password?: boolean }; registration_enabled?: boolean; email_enabled?: boolean; environment_label?: string; options?: Partial<OptionValues> & {programming_languages?: string[]} };
export const signIn = { entra: false, google: false, email: true, password: true, registration: false };
export function applySessionSettings(session: SessionSettings) {
  applyOptions(session.options);
  configureProgramming(session.options?.programming_languages);
  if (session.organization) {
    const org = session.organization;
    Object.assign(brand, { uploadedLogo: !!org.logo_url, customized: org.name !== data.organization || org.title !== data.title, organization: org.name, title: org.title,
      logo: org.logo_url || logo, horizontalLogo: org.logo_url || horizontalLogo,
      logo_alt: org.logo_url ? org.name : data.logo_alt });
  }
  Object.assign(signIn, session.sign_in, { email: session.email_enabled !== false, registration: session.registration_enabled === true });
}
