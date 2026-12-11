import test from "node:test";
import assert from "node:assert/strict";
import { examDuration } from "./examDuration.ts";

test("exam durations distinguish no limit, one minute and plural minutes", () => {
  const translate = (key: string, values?: Record<string, string | number>) =>
    key.replace("{count}", String(values?.count));
  assert.equal(examDuration(0, translate), "No time limit");
  assert.equal(examDuration(1, translate), "1 minute");
  assert.equal(examDuration(30, translate), "30 minutes");
  assert.equal(examDuration(1440, translate), "1440 minutes");
  assert.equal(examDuration(0, key => `translated: ${key}`), "translated: No time limit");
});
