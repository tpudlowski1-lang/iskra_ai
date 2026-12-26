"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const source = fs.readFileSync("static/assistant.js", "utf8");
const startMarker = '  chatForm.addEventListener("submit", async (event) => {';
const endMarker = "\n  async function restoreBrowserSession() {";
const start = source.indexOf(startMarker);
const end = source.indexOf(endMarker, start);

assert.notEqual(start, -1, "chat submit handler must exist");
assert.notEqual(end, -1, "restoreBrowserSession() must follow chat submit handler");

const submitSource = source.slice(start, end);

function createHarness() {
  let submitHandler;
  const calls = [];
  const messages = [];
  const sandbox = {
    csrfToken: "test-csrf",
    sessionGeneration: 1,
    conversationHistory: [],
    MAX_CONTEXT_MESSAGES: 6,
    chatForm: {
      addEventListener(name, callback) {
        assert.equal(name, "submit");
        submitHandler = callback;
      },
    },
    questionInput: {
      value: "",
      focus() {},
    },
    sendButton: { disabled: false },
    document: {
      getElementById(id) {
        assert.equal(id, "answer-mode");
        return { value: "chat" };
      },
    },
    apiRequest: async (path, options) => {
      calls.push({ path, options });
      return {
        ok: true,
        status: 200,
        json: async () => ({ answer: "answer-" + calls.length, citations: [] }),
      };
    },
    addMessage(role, content) {
      messages.push({ role, content });
    },
  };
  vm.runInContext(submitSource, vm.createContext(sandbox));
  return {
    sandbox,
    calls,
    messages,
    async submit(question) {
      sandbox.questionInput.value = question;
      await submitHandler({ preventDefault() {} });
    },
  };
}

(async () => {
  const harness = createHarness();
  const expectedHistory = [];
  for (let index = 1; index <= 5; index += 1) {
    const question = "question-" + index;
    await harness.submit(question);
    const request = harness.calls[index - 1];
    assert.equal(request.path, "/api/tenant/chat");
    const body = JSON.parse(request.options.body);
    assert.equal(body.question, question);
    assert.deepEqual(body.conversation, expectedHistory);
    expectedHistory.push(
      { role: "user", content: question },
      { role: "assistant", content: "answer-" + index },
    );
    while (expectedHistory.length > 6) expectedHistory.shift();
    assert.deepEqual(JSON.parse(JSON.stringify(harness.sandbox.conversationHistory)), expectedHistory);
  }
  assert.equal(harness.sandbox.conversationHistory.length, 6);
  process.stdout.write("assistant bounded conversation context: PASS (5 turns, 6-message window)\\n");
})().catch((error) => {
  process.stderr.write(String(error && error.stack || error) + "\\n");
  process.exitCode = 1;
});
