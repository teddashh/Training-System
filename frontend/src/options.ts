/** Site options. shared/options.json is the one list; the server sends the stored values with the session. */
import definitions from "../../shared/options.json" with { type: "json" };

export type OptionKey = keyof typeof definitions;
export type OptionValues = Record<OptionKey, boolean>;

function isOptionKey(key: string): key is OptionKey {
  return key in definitions;
}

export const optionKeys = Object.keys(definitions).filter(isOptionKey);
export const optionDefinitions = definitions;
export const optionGroups = [...new Set(optionKeys.map(key => definitions[key].group))].map(label => ({
  label,
  keys: optionKeys.filter(key => definitions[key].group === label),
}));

export function optionDefaults(): OptionValues {
  const values: Partial<OptionValues> = {};
  for (const key of optionKeys) values[key] = definitions[key].default;
  return values as OptionValues;
}

export const options = optionDefaults();

export function applyOptions(values: Partial<OptionValues> | undefined) {
  for (const key of optionKeys) {
    const value = values?.[key];
    if (typeof value === "boolean") options[key] = value;
  }
}
