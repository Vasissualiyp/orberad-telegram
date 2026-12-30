// What the page works out: states, the link of a code, times and mutes.
import assert from 'node:assert/strict';
import { test } from 'node:test';

import * as logic from '../../src/orberad_telegram/static/logic.js';

test('every state of the bot has a word and a colour', () => {
  const states = [
    'off',
    'no_token',
    'bad_token',
    'starting',
    'polling',
    'offline',
    'conflict',
    'locked',
  ];
  for (const state of states) assert.notEqual(logic.stateOf(state).word, state);
  assert.equal(logic.stateOf('polling').tone, 'ok');
  assert.equal(logic.stateOf('conflict').tone, 'bad');
  assert.equal(logic.stateOf('<img>').word, '<img>');
});

test('a state is not said twice', () => {
  assert.equal(logic.stateDetail({ state: 'polling', text: 'Running.' }), '');
  assert.equal(logic.stateDetail({ state: 'off', text: 'The plugin is off.' }), '');
  assert.equal(logic.stateDetail({ state: 'offline', text: 'No answer.' }), 'No answer.');
});

test('setup steps only while there is no working token', () => {
  assert.equal(logic.needsSetup({ state: 'no_token' }), true);
  assert.equal(logic.needsSetup({ state: 'polling' }), false);
  assert.equal(logic.needsSetup({ state: 'offline' }), false);
});

test('the link of a code goes to the bot and nowhere else', () => {
  assert.equal(
    logic.codeLink('orberad_demo_bot', 'KMTW7349'),
    'https://t.me/orberad_demo_bot?start=KMTW7349',
  );
  assert.equal(logic.codeLink('', 'KMTW7349'), '');
  assert.equal(logic.codeLink('a/../b', 'KMTW7349'), '');
  assert.match(logic.codeLink('orberad_demo_bot', 'a&b'), /start=a%26b$/);
});

test('time left counts down and stops at zero', () => {
  assert.equal(logic.timeLeft(605), '10:05');
  assert.equal(logic.timeLeft(9.9), '0:09');
  assert.equal(logic.timeLeft(-3), '0:00');
});

test('a mute that has passed is no mute', () => {
  const now = Date.parse('2030-06-01T10:00:00Z');
  assert.equal(logic.mutedUntil({ muted_until: null }, now), 0);
  assert.equal(logic.mutedUntil({ muted_until: '2030-06-01T09:00:00Z' }, now), 0);
  assert.equal(logic.mutedUntil({ muted_until: logic.muteValue(1800, now) }, now), now + 1800_000);
});

test('the config lines turn the plugin on and never allow answers unasked', () => {
  assert.match(logic.configLines(), /enabled = true/);
  assert.doesNotMatch(logic.configLines(), /answer_from/);
  assert.match(logic.configLines(true), /answer_from = \["telegram.chat"\]/);
});

test('a time that cannot be read is unknown', () => {
  assert.equal(logic.day('gibberish'), 'unknown');
  assert.notEqual(logic.day('2030-06-01T10:00:00Z'), 'unknown');
});
