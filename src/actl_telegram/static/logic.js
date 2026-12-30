// What the page works out from what the server says. No document here.

export const KINDS = [
  ['permission', 'Permission prompts'],
  ['question', 'Questions'],
  ['error', 'Errors'],
  ['done', 'Finished'],
  ['limited', 'At a limit'],
];

export const MUTES = [
  ['Mute 30 min', 1800],
  ['Mute 2 h', 7200],
];

const TONES = { polling: 'ok', starting: 'warn', off: 'idle', offline: 'warn', locked: 'warn' };

/** The colour and the word of a state of the bot. */
export function stateOf(state) {
  const words = {
    off: 'Off',
    no_token: 'No token',
    bad_token: 'Token refused',
    starting: 'Starting',
    polling: 'Running',
    offline: 'Offline',
    conflict: 'Bot in use elsewhere',
    locked: 'Run by another server',
  };
  return { word: words[state] ?? state, tone: TONES[state] ?? 'bad' };
}

/** The words after the state's own: nothing when they only say it again. */
export function stateDetail(status) {
  const again = String(status.text ?? '').replace(/\.$/, '') === stateOf(status.state).word;
  if (status.state === 'off') return '';
  return again ? '' : String(status.text ?? '');
}

/** The setup steps are shown until the bot has been reached with a token that works. */
export function needsSetup(status) {
  return ['off', 'no_token', 'bad_token'].includes(status.state);
}

export function codeLink(bot, code) {
  if (!/^[A-Za-z0-9_]{3,64}$/.test(bot ?? '')) return '';
  return `https://t.me/${bot}?start=${encodeURIComponent(code)}`;
}

export function timeLeft(seconds) {
  const left = Math.max(0, Math.floor(seconds));
  return `${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}`;
}

export function mutedUntil(prefs, nowMs) {
  const until = Date.parse(prefs.muted_until ?? '');
  return until > nowMs ? until : 0;
}

export function muteValue(seconds, nowMs) {
  return new Date(nowMs + seconds * 1000).toISOString();
}

/** The config lines a person copies. */
export function configLines(botNeedsAnswers = false) {
  const lines = ['[plugins.telegram]', 'enabled = true', 'token_file = "~/.config/tg-token"'];
  if (botNeedsAnswers) lines.push('', '[agents]', 'answer_from = ["telegram.chat"]');
  return lines.join('\n');
}

/** When a chat was linked or used, as the person's browser writes a day. */
export function day(value) {
  const at = typeof value === 'number' ? value * 1000 : Date.parse(value ?? '');
  if (!Number.isFinite(at)) return 'unknown';
  return new Date(at).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}
