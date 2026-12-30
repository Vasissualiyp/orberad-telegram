// "Link a chat": a code made after the person proved who they are, and the time it lasts.
import { button, clear, h, keepingFocus } from './dom.js';
import { codeLink, timeLeft } from './logic.js';

const ROUTE = '/api/channels/telegram.chat/code';
const RIGHTS =
  'Linking a chat gives it rights over your agents: whoever uses it can read them, write to them, ' +
  'start new ones and answer their prompts, as far as config.toml allows.';

const rights = () => h('p', { 'data-testid': 'telegram-rights', text: RIGHTS });

export function linkBox(sdk) {
  const root = h('div', { class: 'tg-link' });
  let timer = 0;
  let bot = '';

  const idle = (note = '') => {
    clearInterval(timer);
    clear(
      root,
      rights(),
      button('Link a chat', make, 'primary'),
      note && h('p', { class: 'tg-warn', role: 'alert', text: note }),
    );
  };

  const show = (found) => {
    const ends = Date.now() + found.expires_in_s * 1000;
    const left = h('span');
    const href = codeLink(bot, found.code);
    const tick = () => {
      const seconds = (ends - Date.now()) / 1000;
      if (seconds <= 0) idle('The code ran out. Make a new one.');
      else left.textContent = timeLeft(seconds);
    };
    clear(
      root,
      h(
        'div',
        { class: 'tg-box' },
        rights(),
        h('p', { text: bot ? `Send this to @${bot}:` : 'Send this to your bot:' }),
        h('p', { class: 'tg-code', 'data-testid': 'telegram-code', text: `/pair ${found.code}` }),
        href &&
          h('a', {
            class: 'btn',
            href,
            target: '_blank',
            rel: 'noopener noreferrer',
            text: 'Open the bot in Telegram',
          }),
        h('p', { class: 'tg-muted' }, 'Time left: ', left),
        h('p', {
          class: 'tg-muted',
          text: 'Nothing happens in the chat? The code was wrong or too old.',
        }),
        button('Done', () => idle()),
      ),
    );
    clearInterval(timer);
    timer = setInterval(tick, 1000);
    tick();
  };

  async function make() {
    try {
      // core asks "Confirm it is you" when it wants a fresh proof, and the call is made again
      show(await sdk.stepUp(() => sdk.api.post(ROUTE, { via: 'click' })));
    } catch (error) {
      keepingFocus(root, () => idle(error.code === 'step_up' ? '' : error.message));
    }
  }

  idle();
  return {
    el: root,
    setBot: (name) => (bot = name),
    destroy: () => clearInterval(timer),
  };
}
