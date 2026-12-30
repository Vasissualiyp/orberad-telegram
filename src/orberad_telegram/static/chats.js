// The linked chats: what each is told, and ending a link.
import { button, h } from './dom.js';
import { day, KINDS, mutedUntil, MUTES, muteValue } from './logic.js';

function kinds(chat, save) {
  return h(
    'fieldset',
    { class: 'tg-kinds' },
    h('legend', { text: 'Tell this chat about' }),
    KINDS.map(([kind, label]) => {
      const box = h('input', {
        type: 'checkbox',
        'data-kind': kind,
        onchange: (event) => save({ kinds: { [kind]: event.target.checked } }),
      });
      box.checked = Boolean(chat.prefs.kinds[kind]);
      return h('label', { class: 'tg-check' }, box, label);
    }),
  );
}

// Times typed and not yet saved, by device: the card is drawn again when anything of it changes.
const drafts = new Map();

function quiet(chat, save) {
  const saved = chat.prefs.quiet ?? ['', ''];
  const draft = drafts.get(chat.device) ?? [...saved];
  const field = (label, index) => {
    const oninput = (event) => {
      draft[index] = event.target.value;
      drafts.set(chat.device, draft);
    };
    const name = `Quiet ${label.toLowerCase()}`;
    const value = draft[index];
    const input = h('input', { type: 'time', value, 'aria-label': name, oninput });
    return h('label', { class: 'tg-field' }, h('span', { text: label }), input);
  };
  const keep = () => {
    if (!draft[0] || !draft[1]) return;
    drafts.delete(chat.device);
    save({ quiet: [draft[0], draft[1]] });
  };
  const off = () => {
    drafts.delete(chat.device);
    save({ quiet: null });
  };
  return h(
    'fieldset',
    { class: 'tg-quiet' },
    h('legend', { text: 'Quiet hours' }),
    field('From', 0),
    field('To', 1),
    button('Save', keep),
    chat.prefs.quiet && button('Off', off),
  );
}

function mute(chat, save) {
  const until = mutedUntil(chat.prefs, Date.now());
  return h(
    'div',
    { class: 'tg-row' },
    MUTES.map(([label, seconds]) =>
      button(label, () => save({ muted_until: muteValue(seconds, Date.now()) })),
    ),
    until > 0 && button('Unmute', () => save({ muted_until: null })),
  );
}

/** Said at the top of the card while it holds. */
function muted(chat) {
  const until = mutedUntil(chat.prefs, Date.now());
  if (!until) return null;
  return h('p', { class: 'tg-warn', text: `Muted until ${day(until / 1000)}. Nothing is sent.` });
}

export function chatCard(chat, act) {
  const save = (changes) => act.prefs(chat.device, changes);
  return h(
    'article',
    { class: 'tg-chat', 'data-testid': 'telegram-chat' },
    h('h3', { text: chat.name }),
    h('p', { class: 'tg-muted', text: `Linked ${day(chat.since)}, used ${day(chat.last_seen)}` }),
    muted(chat),
    h('p', {
      class: chat.answers ? '' : 'tg-muted',
      text: chat.answers ? 'Can answer prompts.' : `Cannot answer prompts: ${chat.why}.`,
    }),
    chat.blocked &&
      h('p', {
        class: 'tg-warn',
        text: 'Telegram refuses messages to it. Write to the bot to start again.',
      }),
    kinds(chat, save),
    quiet(chat, save),
    mute(chat, save),
    h(
      'div',
      { class: 'tg-row' },
      button('Send a test', () => act.test(chat.device)),
      button('Unlink', () => act.unlink(chat), 'danger'),
    ),
  );
}
