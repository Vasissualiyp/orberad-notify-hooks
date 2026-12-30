# orberad-notify-hooks

<img src="docs/orberad.svg" align="right" width="72" alt="The logo of Orberad">

Get told on your desktop, by webhook or through [ntfy](https://ntfy.sh) when an agent needs you or
finishes, and again when it has waited too long. A plugin of
[Orberad](https://github.com/Vasissualiyp/orberad).

![orberad notify-hooks shows the channels, sends a test note, and what the webhook received](docs/screenshots/channels.png)

## What it does

The base decides when a note is raised (an agent needs permission, asks a question, hits an error,
finishes) and applies its device policy. This plugin adds channels for those notes, each off until you
configure it:

- `desktop`: a notification on the machine that runs `orberad web serve`.
- `webhook`: an HTTP POST of a small JSON object to a URL ([what it holds](docs/webhook.md)).
- `ntfy`: a message to an ntfy server and topic. There is no default server.

A reminder can tell you when an agent has been waiting for a permission or an answer longer than a set
time. It is off by default. No channel can answer a prompt or change an agent.

## What you need

- Orberad, interface 1.10 or newer (below 2). No other plugin.
- Desktop: `notify-send` (libnotify) on Linux, nothing on macOS, or a command of your own.
- Webhook: something that receives it (n8n, Home Assistant, a script).
- ntfy: an ntfy server.

## Install

1. Install [Orberad](https://github.com/Vasissualiyp/orberad) and check it with `orberad doctor`.
2. Add the plugin. It shows what it declares and asks before it installs:

   ```
   orberad plugin add https://github.com/Vasissualiyp/orberad-notify-hooks
   ```

3. Switch a channel on in `~/.config/orberad/config.toml`. The smallest one:

   ```toml
   [plugins.notify-hooks.desktop]
   enabled = true
   ```

4. Restart the web server: `orberad web restart`. Notes come from the web server, so it has to run.
5. See that it works: `orberad notify-hooks test` prints `desktop  sent` and a notification appears.

**From a checkout** instead of step 2:

```toml
[plugins]
paths = ["~/src/orberad-notify-hooks"]
```

**Update, switch off, remove** (restart the web server after each):

```
orberad plugin update notify-hooks
orberad plugin disable notify-hooks     # back on: orberad plugin enable notify-hooks
orberad plugin remove notify-hooks      # --purge also deletes its state and settings
```

## Use it

`orberad notify-hooks` lists the channels and says what is missing; `orberad notify-hooks test` sends a note of
kind `test` through every enabled channel (`--channel ID` for one), past the kind list and the gap. It
exits 0 when all worked, 3 when one failed and 2 when none is enabled. Both take `--json`. They are for
a person; agents are refused. A setting with a wrong value adds a line `setting: ...`. The command reads
secrets with your shell's environment, which may differ from the server's.

## Examples

The desktop channel is in the install steps. Its own `command` may use `{title}`, `{text}`, `{urgency}`, `{kind}` and `{link}`. It is run without a
shell. End your program's options with `"--"` before agent text, if it understands that.

```toml
[plugins.notify-hooks.webhook]
enabled = true
url = "https://hooks.example.com/orberad"
header = "Authorization"
header_file = "~/.config/orberad-secrets/hook-header"
```

```toml
[plugins.notify-hooks.ntfy]
enabled = true
server = "https://ntfy.example.com"
topic_file = "~/.config/orberad-secrets/ntfy-topic"
token_env = "NTFY_TOKEN"
```

### Reminder

```toml
[plugins.notify-hooks.reminder]
enabled = true
after_min = 15   # 1 to 1440
repeat_min = 60  # 0: once; else 5 to 1440
max_count = 3    # reminders per wait, 1 to 20
words = ["needs_permission", "waiting_input"]  # card states that count as waiting
```

It covers every agent the server shows, also those on other machines. Subagents and marked or
dismissed agents are left out, and nothing is sent about a machine that is out of reach. Where the
base's notifications run (in `orberad web serve`), a reminder is one of its notes (kind
`notify-hooks.reminder`), so paired devices get it too and the device policy applies.

## Settings

In `config.toml`, under `[plugins.notify-hooks]`, or on the Settings page of the web app (More >
Plugins > Settings). A wrong value is replaced by its default and listed by `orberad notify-hooks`.
Changes take effect when the server restarts.

The Settings page changes switches, kinds and limits only. What says which program runs, what is
read or where notes go is set in `config.toml` alone: `link_base`, `desktop.command`, every address,
`topic`, `header`, `allow_http` and every `*_file` and `*_env` setting.

| Setting          | Default                                                            | Meaning                                                                  |
| ---------------- | ------------------------------------------------------------------ | ------------------------------------------------------------------------ |
| `kinds`          | `permission`, `question`, `error`, `done`, `notify-hooks.reminder` | The note kinds the channels carry                                        |
| `min_gap_s`      | 10                                                                 | One note per agent and kind per channel in this many seconds (0 to 3600) |
| `burst_max`      | 30                                                                 | Sends per channel per 10 minutes, then notes are dropped (1 to 1000)     |
| `include_screen` | false                                                              | Add the end of the agent's screen (webhook and ntfy only)                |
| `screen_lines`   | 20                                                                 | Lines of the screen (1 to 100)                                           |
| `screen_chars`   | 1500                                                               | Characters of the screen (100 to 4000)                                   |
| `link_base`      | `""`                                                               | Such as `https://agents.example.com`: turns a note's path into a link    |

Each of `desktop`, `webhook` and `ntfy` has `enabled` (false), `kinds` (empty: the global list) and
`timeout_s` (5, from 0.1 to 60), and:

| Table             | Setting                            | Meaning                                                                     |
| ----------------- | ---------------------------------- | --------------------------------------------------------------------------- |
| `desktop`         | `command`                          | The command as a list of words; empty: the default for this system          |
| `webhook`         | `url`, `url_file`, `url_env`       | Where to post. A URL with a token in it is a secret: use a file or variable |
| `webhook`         | `header`                           | Name of an extra header, such as `Authorization`                            |
| `webhook`         | `header_file`, `header_env`        | Its value                                                                   |
| `ntfy`            | `server`                           | Such as `https://ntfy.example.com`                                          |
| `ntfy`            | `topic`, `topic_file`, `topic_env` | The topic                                                                   |
| `ntfy`            | `token_file`, `token_env`          | An access token, if the server wants one                                    |
| `webhook`, `ntfy` | `allow_http`                       | Allow `http://` to another machine (false)                                  |

`https://` is required, except to this machine. Redirects are not followed.

### Secrets

Header values and tokens are never written in the settings: give a file or the name of an
environment variable (of the server's environment). A secret file must be a regular file of at most
4096 bytes that only you can read:

```sh
chmod 600 ~/.config/orberad-secrets/ntfy-topic
```

## Privacy and security

- Nothing is sent until you enable a channel.
- A note's title holds the agent's name or short id and a phrase; its text holds where it works
  (such as the last two folder names). Webhook and ntfy receive these, the kind, the agent's
  reference and times; desktop notifications show title and text.
- The agent's screen is sent only with `include_screen = true`, only to webhook and ntfy. Escape
  sequences are removed and secrets redacted with the base's patterns, plus those of
  `ORBERAD_REDACT_EXTRA`. Redaction is pattern based and can miss things. The screen is cut to
  `screen_lines` lines and then to the last `screen_chars` characters of those.
- Anyone who knows a topic on a public ntfy server can read it. Treat the topic as a secret.
- Logs and errors name a setting, never its secret value.

## Limits and what is not verified

- Tested with a stand-in `notify-send` and a local stand-in HTTP receiver. No real desktop, ntfy server or
  webhook service was used, and nothing was tried on macOS.

## For other plugins

This plugin adds the note kind `notify-hooks.reminder`. To notify, raise a note through the base's
`core.notify` service, not through this plugin.

## Development

Python 3.11 or newer and a checkout of orberad. The plugin itself is not installed and
`PYTHONPATH` is not needed: the tests load it from this directory.

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e "path/to/orberad[dev]"   # pytest, Playwright, ruff
playwright install chromium                    # for the browser tests

python -m pytest -q
ruff format --check . && ruff check .
orberad plugin check .
```

## Licence

AGPL-3.0-or-later. See [LICENSE](LICENSE).
