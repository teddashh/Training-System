import test from "node:test";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import { browserProof } from "./sebProof.ts";

test("SEB page API only for participating routes and a fresh callback result", async () => {
  let calls = 0;
  const expected = randomBytes(32).toString("hex");
  const security = {
    configKey: "",
    updateKeys(ready: () => void) {
      calls++;
      this.configKey = expected;
      queueMicrotask(ready);
    },
  };
  for (const route of ["auth/session/", "guest/exchange/", "exams/1/seb/", "attempts/abc/inspection/", "../guest/exam/",
                       "https://example.test/api/guest/exam/"]) {
    assert.equal(await browserProof(route, security), undefined);
  }
  assert.equal(calls, 0);
  for (const route of ["exams/45/start/", "guest/exam/", "attempts/abc/", "attempts/abc/heartbeat/",
                       "attempts/abc/questions/1/answer/", "attempts/abc/questions/1/attachments/abc/"]) {
    assert.equal(await browserProof(route, security), expected);
  }
  assert.equal(calls, 6);
  assert.equal(await browserProof("guest/exam/", {configKey: "invalid"}), undefined);
  assert.equal(await browserProof("guest/exam/", {configKey: expected}), expected);
  assert.equal(await browserProof("guest/exam/", {updateKeys() {throw Error();}}), undefined);
  assert.equal(await browserProof("guest/exam/", {updateKeys() {}}, 5), undefined);
});
