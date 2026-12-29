const assert = require("node:assert/strict");
const test = require("node:test");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

function fixture(allow, clipboard) {
  const handlers = {};
  const button = { dataset: { submittingLabel: "Working" }, textContent: "Save", disabled: false };
  const copy = { addEventListener: (name, handler) => handlers[name] = handler };
  const form = {
    dataset: { confirmDelete: "Confirm?" },
    addEventListener: (name, handler) => handlers[name] = handler,
    querySelectorAll: (selector) => selector.includes(":enabled") ?
      (button.disabled ? [] : [button]) : ("originalLabel" in button.dataset ? [button] : []),
  };
  const document = {
    addEventListener: (_, handler) => handler(),
    querySelectorAll: (selector) => selector.includes("submitting") && !form.dataset.submitting ? [] : [form],
    querySelector: () => copy,
    getElementById: () => ({ innerText: "Fictional preview" }),
  };
  const window = {
    confirm: () => allow,
    isSecureContext: true,
    addEventListener: (name, handler) => handlers[name] = handler,
  };
  const source = fs.readFileSync(path.join(__dirname, "../static/js/app.js"), "utf8");
  vm.runInNewContext(source, { document, window, navigator: { clipboard } });
  function submit() {
    let canceled = false;
    handlers.submit({ preventDefault: () => { canceled = true; } });
    return !canceled;
  }
  return { submit, button, copy, handlers };
}

test("cancel confirmation leaves form usable", () => {
  const view = fixture(false);
  assert.equal(view.submit(), false);
  assert.equal(view.button.disabled, false);
});
test("only one submit is accepted until a cached page returns", () => {
  const view = fixture(true);
  assert.equal(view.submit(), true);
  assert.equal(view.button.disabled, true);
  assert.equal(view.button.textContent, "Working");
  assert.equal(view.submit(), false);
  view.handlers.pageshow({ persisted: true });
  assert.equal(view.button.disabled, false);
  assert.equal(view.button.textContent, "Save");
  assert.equal(view.submit(), true);
});
test("copy preview displays success and handles unavailable clipboard", async () => {
  let copied;
  const view = fixture(true, { writeText: async text => { copied = text; } });
  await view.handlers.click();
  assert.equal(copied, "Fictional preview");
  assert.equal(view.copy.textContent, "Copied");
  const blocked = fixture(true);
  await blocked.handlers.click();
  assert.match(blocked.copy.textContent, /unavailable/);
});
