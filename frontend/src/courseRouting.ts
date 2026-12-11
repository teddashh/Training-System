/** Learner links share My Training; only managers retain the legacy catalog. */
export function learnerCoursePage(access: 'none' | 'own' | 'all', search: string): boolean {
  const params = new URLSearchParams(search);
  return access === 'none' || (params.has('course') && ['', 'register', 'learn'].includes(params.get('action') || ''));
}
