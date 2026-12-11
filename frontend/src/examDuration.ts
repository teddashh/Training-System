type Translate = (key: string, values?: Record<string, string | number>) => string;

/** Exam durations use zero for no limit; course durations have their own meaning. */
export function examDuration(minutes: number, t: Translate): string {
  return minutes === 0
    ? t("No time limit")
    : t(minutes === 1 ? "{count} minute" : "{count} minutes", { count: minutes });
}
