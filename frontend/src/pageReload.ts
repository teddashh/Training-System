/** Whether a missing page file is answered with a reload: once in five minutes, never during an exam, and
 * never for a language file, whose failure leaves the current screen in place. */
export function shouldReloadPage({ languageLoading, route, lastReload, now }: {
  languageLoading: boolean;
  route: string;
  lastReload: number;
  now: number;
}) {
  return !languageLoading && !route.startsWith('/attempt/') && (!lastReload || now - lastReload >= 5 * 60 * 1000);
}
