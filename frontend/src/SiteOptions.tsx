import { useState } from 'react';
import { api } from './api';
import { t, useLocale } from './i18n';
import { applyOptions, optionDefinitions, optionGroups, options, type OptionKey, type OptionValues } from './options';
import { ErrorBox } from './ui';

export default function SiteOptions({ values, onChange }: { values: OptionValues; onChange: (values: OptionValues) => void }) {
  useLocale();
  const [pending, setPending] = useState<Partial<Record<OptionKey, boolean>>>({});
  const [error, setError] = useState('');

  async function change(key: OptionKey, checked: boolean) {
    setPending(previous => ({ ...previous, [key]: true }));
    setError('');
    try {
      const updated = await api<{ options: OptionValues }>('settings/options/', 'PUT', { [key]: checked });
      // Answers can arrive out of order: take only this switch from each one.
      const next = { ...options, [key]: updated.options[key] };
      applyOptions(next);
      onChange(next);
      window.dispatchEvent(new Event('training-settings'));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setPending(previous => ({ ...previous, [key]: false }));
    }
  }

  return <section className="panel settings-section site-options" aria-label={t('Options')}>
    <div className="management-section-heading"><h2>{t('Options')}</h2></div>
    <div className="settings-body">
      <ErrorBox message={error} />
      {optionGroups.map(group => <div className="site-option-group" key={group.label}>
        <h3>{t(group.label)}</h3>
        {group.keys.map(key => <label className="checkbox-label setting-switch" key={key}>
          <input type="checkbox" role="switch" checked={values[key]} disabled={pending[key]}
            onChange={event => void change(key, event.target.checked)} />
          <span>{t(optionDefinitions[key].label)}</span>
        </label>)}
      </div>)}
    </div>
  </section>;
}
