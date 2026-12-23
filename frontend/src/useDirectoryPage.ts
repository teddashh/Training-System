import { useEffect, useState } from 'react';
import { api } from './api';

export type DirectoryPage<T> = { results: T[]; total: number; page: number; page_size: number; departments: string[] };

/** Audience endpoints return people, other directories return results. Hide stale rows on query changes. */
export function useDirectoryPage<T>(path: string, params: Record<string, string | number>, enabled = true) {
  const query = new URLSearchParams(Object.entries(params).map(([key, value]) => [key, String(value)])).toString();
  const [version, setVersion] = useState(0);
  const [data, setData] = useState<DirectoryPage<T>>({ results: [], total: 0, page: 1, page_size: 50, departments: [] });
  const [loading, setLoading] = useState(true), [error, setError] = useState('');
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    setLoading(true);
    setError('');
    const timer = setTimeout(() => {
      api<DirectoryPage<T> & { people?: T[] }>(path + '?' + query, 'GET', undefined, 30_000)
        .then(result => {
          if (active) setData({ ...result, results: result.results || result.people || [], departments: result.departments || [] });
        })
        .catch(e => { if (active) setError(e.message); })
        .finally(() => { if (active) setLoading(false); });
    }, 200);
    return () => { active = false; clearTimeout(timer); };
  }, [path, query, version, enabled]);
  return { data: loading || error ? { ...data, results: [] } : data, loading, error, reload: () => setVersion(v => v + 1) };
}
