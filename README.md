# orberad-telegram

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

See, read and answer your coding agents from a private Telegram chat with your own bot. A plugin of
[Orberad](https://github.com/Vasissualiyp/orberad).

<img src="docs/screenshots/message-permission.png" width="390" alt="A message that shows a permission prompt with a button for each option">

*Drawn from the message the plugin sends; not a screenshot of Telegram.*

## What it does

- Tells the chat when an agent asks for permission, asks a question, fails or finishes.
- Lists agents, shows their state, last turns, screen and usage limits.
- Writes to an agent: reply to its message, write `@name text`, or `/attach` to it.
- Starts a new agent after you confirm it, and continues agents whose usage limit has ended.
- Answers prompts with buttons, only if you allow it.

A chat can never stop or delete an agent, trust a folder, change core's settings or switch a model.

## What you need

- Orberad, interface 1.18 or newer (below 2). No other plugin.
- A Telegram account, and a bot of your own that nothing else uses.
- Optional: Chromium, to send screens as pictures.

## Install

1. Install [Orberad](https://github.com/Vasissualiyp/orberad) and check it with `orberad doctor`.
2. Add the plugin. It shows what it declares and asks before it installs:

   ```
   orberad plugin add https://github.com/Vasissualiyp/orberad-telegram
   ```

3. **Make a bot.**
   1. In Telegram, open a chat with @BotFather.
   2. Send `/newbot`. Give a display name, then a user name that ends in `bot`.
   3. Copy the token it answers with. The token is the key to the bot. If it leaks, `/revoke` replaces it.
   4. Send `/setjoingroups`, pick the bot, choose *Disable*. The plugin ignores groups anyway.

   Use a new bot. If another program takes the bot's updates (by webhook or polling), the plugin shows
   "Another program uses this bot, or it has a webhook."

4. **Make the token file.** This keeps the token out of your shell history: paste it when the command waits,
   then press Enter. An editor works too.

   ```sh
   mkdir -p ~/.config
   (umask 077; read -rs token; printf '%s\n' "$token" > ~/.config/tg-token)
   chmod 600 ~/.config/tg-token
   ```

5. Add to `config.toml`, then `orberad web restart`:

   ```toml
   [plugins.telegram]
   enabled = true
   token_file = "~/.config/tg-token"
   ```

6. **Link your chat.** Linking gives the chat rights over your agents: whoever uses it can read them, write
   to them, start new ones and answer their prompts, as far as `config.toml` allows. Open the page
   *Telegram* and press *Link a chat*, or run `orberad telegram pair`. Send the `/pair CODE` it shows to your
   bot. The bot answers "This chat is linked". A code lasts 5 minutes and works once. A link made by the
   command line can read and write, but not answer prompts. When the page asks "Confirm it is you", use your
   passkey, your password or the code of `orberad web login code`.

7. See that it works: the page says *Running*, `orberad telegram status` lists the chat, and *Send a test* on
   the page sends a message.

**From a checkout** instead of step 2:

```toml
[plugins]
paths = ["~/src/orberad-telegram"]
```

**Update, switch off, remove** (restart the web server after each):

```
orberad plugin update telegram
orberad plugin disable telegram     # back on: orberad plugin enable telegram
orberad plugin remove telegram      # --purge also deletes its state and settings
```

**Unlink a chat** with *Unlink* on the page or on core's Devices page, `orberad telegram unpair`, or `/unpair`
in the chat.

## Allow answers

This is off by default. Without it the chat shows prompts and you answer them on the page. To turn it on:

```toml
[agents]
answer_from = ["telegram.chat"]
```

Restart the web server, then link the chat from the page. By this you give whoever holds your unlocked
phone, or your Telegram account, the right to answer your agents' prompts until you unlink the chat.

A button is offered only when the whole prompt is in the message. A prompt that is cut, hides characters
or is a menu of the program itself has no button. Typed text never answers a permission prompt. A prompt
that changed is not answered: the new one is shown. A button works once, for an hour, and not after a
restart of the web server: a tap on an old one says that it no longer works, and the prompt comes again if
the agent still waits.

<img src="docs/screenshots/message-answered.png" width="390" alt="The same message after the tap: it says which option was chosen and when">

*Drawn from the message the plugin sends; not a screenshot of Telegram.*

For agents on another machine, `orberad` must be reachable there over ssh: see core's
[docs/hosts.md](https://github.com/Vasissualiyp/orberad/blob/main/docs/hosts.md).

## Use it

| Command | What it does |
| --- | --- |
| `/menu`, `/help` | a panel of buttons, and help |
| `/agents`, `/inbox`, `/status` | agents, those that need you, counts |
| `/agent`, `/turns`, `/screen` | one agent: state, last turns (3, at most 10), terminal |
| `/limits` | usage limits and when they reset |
| `/attach`, `/detach` | send plain messages to one agent; ends after 30 minutes of silence |
| `/new`, `/continue` | start an agent; continue after a usage limit |
| `/notify`, `/mute` | what you are told of, quiet hours, mute |
| `/unpair` | unlink this chat |

Without a name, `/turns` and `/screen` take the agent you reply to, the attached one or the only one.
A photo with a caption goes to the agent too. While attached, `//cmd` sends a slash command to the agent, and
the chat is told whenever that agent stops, whatever `/notify` and `/mute` say.
A message that reaches the bot more than 10 minutes late is not sent until you press *Send now*.

<p>
<img src="docs/screenshots/message-question.png" width="270" alt="A question of an agent with its choices">
<img src="docs/screenshots/message-list.png" width="270" alt="The list of agents">
<img src="docs/screenshots/message-done.png" width="270" alt="A note that an agent has finished, with its last words">
</p>

*Drawn from the message the plugin sends; not a screenshot of Telegram.*

On the page you choose what each chat is told, its quiet hours and mute:

![The Telegram page with one linked chat and its settings](docs/screenshots/page-linked.png)

<img src="docs/screenshots/phone-setup.png" width="300" alt="The Telegram page on a phone before setup, with the steps">

The linked chat is a device of core, listed with the others:

![Core's Devices page with the linked Telegram chat](docs/screenshots/page-devices.png)

## Settings

`[plugins.telegram]` in `config.toml`. "file" means only the config file can set it, because it names a file,
address or program, or widens what leaves the computer.

| Setting | Default | Where | Meaning |
| --- | --- | --- | --- |
| `enabled` | `false` | file | run the bot in the web server |
| `token_file` | empty | file | file with the bot token, mode 600 |
| `api_base` | `https://api.telegram.org` | file | the Bot API; `https`, or `http` on this computer only |
| `names_only` | `false` | file | send names and states only, no text of any agent |
| `web_url` | empty | file | address of your server, for an *Open page* button (not with `names_only`) |
| `browser` | empty | file | a Chromium that draws screens; empty: screens as text |
| `delay_s` | `20` | web | seconds a state must hold before the chat is told (0 to 3600) |

## Privacy and security

- Everything shown in the chat passes Telegram's servers, and so does what you write there. Bot chats are
  not end-to-end encrypted: Telegram can read them. That is agent names, states, prompts, answers and
  screens.
- With `names_only = true` no text of an agent is sent: names, states, times and counts only. There are then
  no answer buttons, turns, screens or new agents.

  <img src="docs/screenshots/message-names-only.png" width="390" alt="A permission notice in names only mode: the agent and its state, no command">

  *Drawn from the message the plugin sends; not a screenshot of Telegram.*

- Text that looks like a secret is masked before it is sent. This catches common forms, not every secret.
- The bot answers only the linked chat. Anyone else gets no answer, except that a right code links them
  while one is waiting. Groups and channels are ignored. Anyone can see its command list.
- Linking or unlinking a chat on the page needs a fresh proof that it is you: a passkey, your password or
  a code from the host, at most 10 minutes old unless you changed core's setting.
- Ten wrong codes sent while a code waits stop linking for 15 minutes. Linked chats go on.
- The token is read from your file and never shown or logged. Every program that runs as you can read that
  file. Plugins run with your rights and are not sandboxed.
- An agent that runs `orberad telegram` is refused. This guards against mistakes, not against a program that
  hides where it comes from: to core that is you at the command line. What it links can read and write, but
  not answer prompts. The page shows every linked chat.
- The plugin talks to the address in `api_base` only, without redirects or proxies.

## Limits and not verified yet

- Never tried against the real Telegram. All tests use a stand-in Bot API on this computer.
- The BotFather steps above are written from Telegram's public bot documentation and were not tried.
- One web server per computer runs the bot.
- A restart forgets buttons and attachments. The chat stays linked.
- No voice messages, no groups, and no files sent from an agent to the chat.

## For other plugins

The plugin declares the person channel `telegram.chat`. It offers no point of its own and no tool.

## Development

In a checkout, with core installed in the same Python environment:

```sh
scripts/check full       # lint, tests, JavaScript tests, browser tests
orberad plugin check .
```

To try the bot by hand without Telegram, run the stand-in Bot API, open the address it prints, and set
`api_base` to that address and `token_file` to the file it writes:

```sh
python tests/fake_bot_api.py --port 8099 --token-file /tmp/demo/token
```

The pictures are made again with
`TELEGRAM_FIGURES=$PWD/docs/screenshots python -m pytest tests/e2e`. The browser tests need Playwright
with Chromium.

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE).
