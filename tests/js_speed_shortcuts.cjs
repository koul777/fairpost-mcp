// The shortcuts that keep web/engine.js fast must not change a single answer.
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const root = path.resolve(__dirname, "..");
const context = { window: {} };
context.globalThis = context.window;
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(root, "web", "data.js"), "utf8"), context);
const engine = fs.readFileSync(path.join(root, "web", "engine.js"), "utf8");
const end = "  global.FairpostEngine = {";
assert.equal(engine.split(end).length, 2);
vm.runInContext(engine.replace(end, `  global.__probe = {
    OTHER_DIGIT_BLOCKS, patternToRegex, findMatches, patternPlan, stripTags,
  };\n${end}`), context);
const probe = context.window.__probe;
const data = context.window.FAIRPOST_DATA;

// A small seeded generator, so that a failure can be repeated.
let state = 20261225;
const random = (limit) => {
  state = (Math.imul(state, 1103515245) + 12345) >>> 0;
  return Math.floor((state / 2 ** 32) * limit);
};
const text = (pieces, longest) => Array.from({ length: 1 + random(longest) }, () => pieces[random(pieces.length)]).join("");

const lists = [];
for (const rule of data.rules) {
  if (rule.trigger.patterns) lists.push(rule.trigger.patterns);
  for (const exclusion of rule.trigger.exclude || []) lists.push([String(exclusion.term)]);
}
for (const slot of Object.values(data.slots)) {
  lists.push(slot.accept_patterns || []);
  for (const component of slot.components || []) lists.push(component.patterns || []);
}
const patterns = [...new Set(lists.flat())];

// Every decimal digit but 0-9 is in the blocks that send a text to "\p{Nd}".
const every = /^\p{Nd}$/u;
for (let code = 0x80; code < 0x110000; code += 1) {
  const character = String.fromCodePoint(code);
  if (every.test(character)) assert.ok(probe.OTHER_DIGIT_BLOCKS.test(character), code.toString(16));
}
assert.equal(probe.OTHER_DIGIT_BLOCKS.test("2026년 ①차 면접 ㎏ ㄱ 가힣 ★ 😀".replace("😀", "")), false);

// On other texts the regex with "0-9" finds what the one with "\p{Nd}" finds.
let digitRegexes = 0;
let found = 0;
const wordsOf = (pattern) => pattern.match(/[가-힣]+|[A-Za-z]+/g) || [];
const common = [" ", " ", "\n", "\t", ",", ".", ":", "/", "-", "~", "(", ")", "1", "2", "30", "35", "2026", "세", "명", "만", "cm", "%", "점"];
for (const pattern of patterns) {
  if (!/\\d/i.test(pattern)) continue;
  digitRegexes += 1;
  const unicode = probe.patternToRegex(pattern);
  const ascii = probe.patternToRegex(pattern, true);
  assert.ok(!ascii.source.includes("Nd"));
  const pieces = [...common, ...common, ...wordsOf(pattern), ...wordsOf(pattern), ...wordsOf(pattern)];
  for (let count = 0; count < 600; count += 1) {
    const sample = text(pieces, 40);
    const spans = (regex) => [...sample.matchAll(regex)].map((match) => [match.index, match[0]]);
    const expected = spans(unicode);
    assert.deepEqual(spans(ascii), expected, `${pattern}\n${sample}`);
    found += expected.length;
  }
}
assert.ok(digitRegexes > 20 && found > 500, `${digitRegexes} ${found}`);
for (const expression of ["\\d", "\\D", "[\\d]", "[\\D]", "[^\\d]", "[^\\D]", "[\\Da]", "[^\\d:]"]) {
  const regexes = [probe.patternToRegex(`re:${expression}`), probe.patternToRegex(`re:${expression}`, true)];
  for (let code = 0; code < 0x11000; code += 1) {
    const character = String.fromCodePoint(code);
    if (probe.OTHER_DIGIT_BLOCKS.test(character)) continue;
    const [expected, actual] = regexes.map((regex) => character.search(regex));
    assert.equal(actual, expected, `${expression} ${code.toString(16)}`);
  }
}
for (const sample of ["３５세 이하", "35세 이하", "٣٥세 이하"]) {
  assert.equal(probe.findMatches(sample, ["re:\\d{2}\\s*세"]).length, 1, sample);
  assert.equal(probe.findMatches(sample, ["re:[^\\D]{2}\\s*세"]).length, 1, sample);
}

// A regex is built when a text first admits its pattern.
probe.findMatches("담당업무: 행정", ["re:우대\\s*\\d+점", "해외 연수"]);
for (const pattern of ["re:우대\\s*\\d+점", "해외 연수"]) {
  const plan = probe.patternPlan(pattern);
  assert.deepEqual([plan.regex, plan.plainRegex, plan.normalizedRegex], [null, null, null], pattern);
}

const tagPieces = ["<", ">", "가", "<b", "/>", " ", "\n", "\u{1f600}"];
for (let count = 0; count < 5000; count += 1) {
  const sample = text(tagPieces, 12);
  assert.equal(probe.stripTags(sample), sample.replace(/<[^>]+>/gu, ""), JSON.stringify(sample));
}
process.stdout.write("ok");
