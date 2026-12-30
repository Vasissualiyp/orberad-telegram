// The Telegram page: what the bot does, how to set it up, what leaves this computer, the chats.
import { chatCard } from './chats.js';
import { button, clear, h, keepingFocus } from './dom.js';
import { linkBox } from './link.js';
import { configLines, needsSetup, stateDetail, stateOf } from './logic.js';

const EVERY_MS = 4000;

const LEAVES =
  'Everything shown in the chat passes Telegram’s servers. Bot chats are not end-to-end ' +
  'encrypted: Telegram can read them. That is agent names, states, prompts, answers, screens and ' +
  'what you write there.';

const NAMES_ON =
  '“Names and states only” is on: no text of an agent is sent. It is set by names_only = true ' +
  'under [plugins.telegram] in config.toml.';
const NAMES_OFF =
  '“Names and states only” is off. To send no text of any agent, set names_only = true under ' +
  '[plugins.telegram] in config.toml.';

function setup(sdk, status) {
  const lines = configLines();
  return h(
    'section',
    { class: 'tg-section', 'data-testid': 'telegram-setup' },
    h('h2', { text: 'Set up' }),
    h(
      'ol',
      { class: 'tg-steps' },
      h('li', { text: 'In Telegram, ask @BotFather for a new bot and copy its token.' }),
      h('li', {
        text: 'Put the token in a file only you can read (mode 600), such as ~/.config/tg-token.',
      }),
      h(
        'li',
        null,
        'Add to config.toml:',
        h('pre', { class: 'tg-pre', text: lines }),
        button('Copy', () => sdk.ui.copy(lines)),
      ),
      h('li', {
        text: 'To answer prompts from the chat, also set answer_from = ["telegram.chat"] under [agents].',
      }),
      h('li', { text: 'Restart the web server.' }),
    ),
    !status.answers.allowed && h('p', { class: 'tg-muted', text: status.answers.why }),
  );
}

function head(status) {
  const { word, tone } = stateOf(status.state);
  const detail = stateDetail(status);
  return h(
    'p',
    { class: 'tg-state', 'data-testid': 'telegram-state' },
    h('strong', { class: `tg-${tone}`, text: word }),
    detail && ` · ${detail}`,
    status.bot && ` · @${status.bot}`,
  );
}

function leaves(status) {
  return h(
    'section',
    { class: 'tg-section', 'data-testid': 'telegram-leaves' },
    h('h2', { text: 'What leaves this computer' }),
    h('p', { text: LEAVES }),
    h('p', { 'data-testid': 'telegram-names', text: status.names_only ? NAMES_ON : NAMES_OFF }),
  );
}

function answers(status) {
  if (status.answers.allowed) return null;
  return h(
    'p',
    { class: 'tg-muted' },
    `Prompts are not answered from a chat: ${status.answers.why}.`,
  );
}

function actions(sdk, reload) {
  const post = async (path, body) => {
    try {
      // core takes these only from a person's click, and an unlink only with a fresh proof
      const found = await sdk.stepUp(() =>
        sdk.api.post(`/api/x/telegram/${path}`, { ...body, via: 'click' }),
      );
      await reload(true);
      return found;
    } catch (error) {
      if (error.code !== 'step_up') sdk.ui.toast(error.message, { tone: 'error' });
      return null;
    }
  };
  return {
    prefs: (device, changes) => post('prefs', { device, ...changes }),
    async test(device) {
      const found = await post('test', { device });
      if (found) sdk.ui.toast(found.text, { tone: found.sent ? 'info' : 'warn' });
    },
    async unlink(chat) {
      const yes = await sdk.ui.confirm({
        title: `Unlink ${chat.name}?`,
        body: 'The chat hears nothing more. A new code links it again.',
        confirmLabel: 'Unlink',
        danger: true,
      });
      if (yes) await post('unlink', { device: chat.device });
    },
  };
}

export function createPage(sdk) {
  return (el) => {
    const status = h('div');
    const chats = h('div', { class: 'tg-chats' });
    const link = linkBox(sdk);
    const linking = h(
      'section',
      { class: 'tg-section' },
      h('h2', { text: 'Link a chat' }),
      link.el,
    );
    const linked = h('section', { class: 'tg-section' }, h('h2', { text: 'Linked chats' }), chats);
    const rest = h('div');
    const root = h('div', { class: 'tg-page' }, status, linking, linked, rest);
    let gone = false;
    let seen = '';

    // the chats are drawn again only when they changed, so that a field being typed in stays
    const draw = (found, force) => {
      const now = JSON.stringify(found);
      if (now === seen && !force) return;
      seen = now;
      const running = !needsSetup(found);
      link.setBot(found.bot);
      clear(status, head(found), !running && setup(sdk, found), running && answers(found));
      linking.hidden = !running;
      linked.hidden = found.chats.length === 0;
      clear(
        chats,
        found.chats.map((chat) => chatCard(chat, act)),
      );
      clear(rest, leaves(found));
    };
    const load = async (force = false) => {
      try {
        const found = await sdk.api.get('/api/x/telegram/status');
        if (!gone) keepingFocus(root, () => draw(found, force));
      } catch (error) {
        if (!gone) clear(status, h('p', { class: 'tg-warn', role: 'alert', text: error.message }));
        seen = '';
      }
    };
    const act = actions(sdk, load);

    el.append(root);
    load();
    const timer = setInterval(load, EVERY_MS);
    return {
      update() {},
      focus() {},
      destroy() {
        gone = true;
        clearInterval(timer);
        link.destroy();
        root.remove();
      },
    };
  };
}
