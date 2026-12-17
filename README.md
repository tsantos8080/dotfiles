# dotfiles

Install with [chezmoi](https://www.chezmoi.io/install):
```
chezmoi init --apply https://github.com/tsantos8080/dotfiles.git
```

On Linux, the bootstrap targets Ubuntu with `main` and `universe` enabled.
System dependencies are installed first (with `sudo`), then mise installs the
pinned tool versions. PHP is compiled once; subsequent applies reuse it. Node
comes exclusively from mise. The Neovim Python provider is installed into mise's
Python. On macOS, Homebrew must already be installed.

The installer preserves the managed `.zshrc`, changes the login shell only when
necessary, and stops on errors. Each script prints its name before running. Open
a new terminal after installation; Bash and Zsh load mise automatically. To
resume an interrupted installation, run `chezmoi apply -v`.

Tool versions live in `dot_config/mise/config.toml.tmpl`. Update them deliberately
and run `.github/scripts/validate.sh` before committing. The Neovim version and
`lazy-lock.json` must be updated together. GitHub Actions also installs the full
configuration as an unprivileged user on clean Ubuntu 26.04, checks PHP
extensions and shell activation, and applies it twice to check repeatability.

### Codex notifications with Pushover (macOS)

The optional Pushover integration is available on macOS, but chezmoi does not
install or enable Codex completion notifications automatically. To enable the
hook explicitly, run
`/usr/bin/python3 ~/.codex/notify-setup.py --install-hook` and restart Codex CLI.
Existing settings are preserved and backed up; an existing different `notify`
hook is left untouched.

Notifications are sent only when all online displays are asleep, as reported by
CoreGraphics. Locking the session alone does not qualify. If the display state
cannot be confirmed, no notification is sent. Notification failures do not
interrupt Codex; the hook has a 20-second execution limit.

Open the visual terminal configurator to register tokens, choose whether
to include response excerpts, inspect display/credential status, and test delivery:

```sh
pushover-config
```

Use the arrow keys to select an option, Enter to confirm, and Esc or q to return
or exit. Credential fields display no input. No additional Python packages are
required. The numbered menu remains available with
`/usr/bin/python3 ~/.codex/notify-setup.py --interactive`.

The integration starts with excerpts disabled on new machines. The API test asks
for explicit confirmation because it sends even when the display is on. Token
entry is hidden. The configurator does not enable the completion hook.

Alternatively, register credentials once per Mac using hidden prompts:

```sh
/usr/bin/python3 ~/.codex/notify.py --configure-credentials
/usr/bin/python3 ~/.codex/notify.py --credentials-status
```

Enter `PUSHOVER_APP_TOKEN` first, then `PUSHOVER_USER_KEY`. They are stored in the
macOS login Keychain, not in Git, chezmoi templates, or the script. No personal
Bitwarden account is required at setup or runtime. Each machine needs its own
local registration; the dotfiles do not distribute credentials.

Response excerpts are **disabled by default on new installations**, suitable
for work machines. Enable them explicitly only if sending response content to
your Pushover account is appropriate. The local setting is not managed by
chezmoi and existing preferences are preserved:

```sh
/usr/bin/python3 ~/.codex/notify-setup.py --summary on
/usr/bin/python3 ~/.codex/notify-setup.py --summary off
```

When enabled, notifications include at most 240 characters from the last reply,
not an AI-generated summary or a secret-filtered response. The project name is
included when available; user prompts are never sent. The current Codex event
does not provide a reliable error status.

Test the integration:

```sh
/usr/bin/python3 ~/.codex/notify.py --screen-status
/usr/bin/python3 ~/.codex/notify.py --test-api
/usr/bin/python3 ~/.codex/notify.py --test-notification
```

`--test-api` deliberately ignores display state and sends a synthetic message;
`--test-notification` respects the display check. API acceptance and display
on/off gating were tested on macOS, and Android receipt was confirmed. Validate
a real native Codex completion after restarting the CLI. See
[the detailed notification guide](dot_codex/private_notify-README.md) for manual
display tests, troubleshooting, and removal.

Sources are `dot_codex/private_executable_notify.py` and
`dot_codex/private_executable_notify-setup.py`. Local settings, credentials,
backups, and logs are not versioned. These files are applied **only on macOS**.
Windows 11, Codex in WSL/Ubuntu, and Claude Code on Ubuntu/GNOME still need their
own implementations and real-system validation. In WSL, display detection must
use the Windows host rather than the Ubuntu guest.

### Keybindings in Neovim

| **Command**        | **Description**                                                     |
|--------------------|---------------------------------------------------------------------|
| `<tab>`            | Switches to the previous buffer.                                   |
| `<leader>t`        | Runs tests using a custom script.                                  |
| `<leader>w`        | Saves the current file.                                            |
| `<leader>gs`       | Toggle split line (TSJToggle).                                     |
| `<leader>gb`       | Toggles GitBlame.                                                  |
| `<leader>lg`       | Opens LazyGit.                                                     |
| `<leader>lf`       | Format code.                                                       |
| `gi`               | Opens the implementation of the current function or variable.      |
| `gr`               | Shows references for the current function or variable.             |
| `K`                | Shows hover information for the item under the cursor.             |
| `r`                | Renames the item under the cursor.                                 |
| `<leader>ff`       | Opens Telescope to search for files.                               |
| `<leader>fo`       | Opens Telescope for recent files (only files from the current directory). |
| `<leader>fg`       | Opens Telescope for Git status.                                    |
| `<leader>fb`       | Opens Telescope to list open buffers.                              |
| `<leader>fb`       | Opens Telescope to list TODOs not pushed yet.                      |
| `<leader>sg`       | Starts live search using Telescope.                                |
| `<leader>e`        | Toggles the visibility of NvimTree (file explorer).                |
| `<leader>E`        | Locates and focuses on the current file in NvimTree.               |
| `s`                | Starts Flash search (works in normal, visual, and operator modes). |
| `S`                | Starts Flash Treesitter search (works in normal, visual, and operator modes). |
| `r`                | Starts remote Flash (works in operator mode).                      |
| `R`                | Starts Treesitter search in operator and visual modes.             |
| `<c-s>`            | Toggles Flash search in command-line mode.                         |

Files changed outside Neovim, for example by Claude Code, reload when you come back to it: a `checktime` autocmd runs on focus, and tmux has `focus-events on`.

### Keybindings in tmux

These use the left Alt and no prefix. The right Alt is AltGr in the `us alt-intl` layout, and GNOME already uses Alt+`.

| **Command**                   | **Description**                                                     |
|-------------------------------|---------------------------------------------------------------------|
| `Alt+1` … `Alt+9`             | Goes to window N.                                                   |
| `Alt+A` / `Alt+D`             | Previous / next window.                                             |
| `Alt+Shift+A` / `Alt+Shift+D` | Moves the current window left / right.                              |
| `Alt+W`                       | Goes back to the last used window.                                  |
| `Alt+S`                       | Window list with preview.                                           |
| `Alt+F`                       | Finds a window by name or folder (fzf).                             |
| `Alt+N`                       | Opens a window in the current folder and asks for its name. Empty keeps the automatic name; Esc opens nothing. |
| `Alt+R`                       | Renames the current window. My open Jira tasks are listed below the field (from the Atlassian MCP, refreshed in the background): Tab moves to one and Enter uses its short name, and typing again goes back to the typed name. `Alt+R` again in the field asks Claude (Haiku) for a name from the folder, branch, last lines of the window and the other window names, in about 2 seconds. Lines that look like secrets are dropped before sending. |
| `Alt+X`                       | Closes the current window after confirming. "cancel" is selected first, so pressing Enter by reflex keeps the window. |

The popups (`Alt+F`, `Alt+N`, `Alt+R`, `Alt+X`) are scripts in `~/.local/bin/tmux-*` (source: `dot_local/bin/executable_tmux-*`).

The status bar shows the git branch of the current pane before the clock, cut at 40 characters.

### Search in zsh (fzf)

| **Command**        | **Description**                                                     |
|--------------------|---------------------------------------------------------------------|
| `Ctrl+R`           | Searches the shell history.                                         |
| `Ctrl+T`           | Searches files and pastes the path. Files come from `fd`, without `.git`, `vendor` and `node_modules`. |

`Alt+C` (folders) is off.

### Keybindings in kitty

kitty opens straight into the tmux session `main`. Detaching (`Ctrl+B` then `D`) leaves a plain zsh in the same window.

Hints pick something on the screen with the keyboard: each match gets a letter, and you type it. They read whatever is on the screen, so they also work inside tmux.

| **Command**                             | **Description**                                         |
|-----------------------------------------|---------------------------------------------------------|
| `Ctrl+Shift+E`                          | Opens a URL.                                            |
| `Ctrl+Shift+P` then `F`                 | Opens a file path. `Shift+F` pastes it instead.         |
| `Ctrl+Shift+P` then `H`                 | Pastes a commit hash.                                   |
| `Ctrl+Shift+P` then `W` / `L`           | Pastes a word / a line.                                 |
| `Ctrl+Shift+Y` then `U`/`F`/`H`/`W`/`L` | Copies a URL / path / hash / word / line to the clipboard. |
| `Ctrl+Shift+=` / `-` / `Backspace`      | Bigger / smaller / default font size.                   |

`Ctrl+Shift+E`, `Ctrl+Shift+P` and the font size keys are kitty defaults. `Ctrl+Shift+Y` is set in `kitty.conf`.

### Diffs (delta)

git, gh-dash (`d`) and lazygit show diffs through delta, set up in the `[delta]` section of `dot_gitconfig`. It takes syntax colors from the terminal palette (`syntax-theme = ansi`), shows line numbers, and `n` / `N` jump between files. PHP hunks are highlighted only when they include the `<?php` line, because bat's PHP syntax starts in HTML mode.

### gh-dash

The config is in `dot_config/gh-dash/config.yml`. It opens with every repo, even inside a project folder; `t` filters to the current repo.

| **Command** | **Description**                                                                 |
|-------------|---------------------------------------------------------------------------------|
| `a`         | Approves the PR. The comment field opens empty, and Enter approves with no comment. |
| `I`         | Reviews the PR with Claude in a tmux window.                                    |
| `S`         | Summarizes the PR with Claude.                                                  |
| `J`         | Opens the Jira task from the branch name.                                       |
| `E`         | Explains CI failures with Claude.                                               |
| `F`         | Fixes review comments with Claude in a worktree.                                |

Assign and unassign are unused, and gh-dash cannot unbind a built-in, so they sit on `f19` and `f20`. Each needs its own key: gh-dash merges keybindings by key, so two built-ins on the same key keep only the last one.

### GNOME extensions (GNOME 42)

My own extensions are in `dot_local/private_share/private_gnome-shell/extensions/`. They declare only GNOME 42, so newer versions ignore them.

| **Extension**                   | **What it does**                                                                 |
|---------------------------------|----------------------------------------------------------------------------------|
| `audio-output-menu@tsantos8080` | Submenu above Bluetooth in the system menu to pick the audio output. Lists only outputs with something plugged in. GNOME 43 and later have this built in. |
| `claude-status@tsantos8080`     | Top bar count of Claude Code sessions waiting for me (question mark) and working (robot), read from the marks the hooks put on tmux window names. Clicking one opens that window in kitty. Hidden when nothing is happening. |
| `pr-review@tsantos8080`         | Top bar count of open PRs where my review was requested by name (team requests are left out). Refreshes every 10 minutes, and the menu opens each PR or gh-dash. Stays right after the Claude indicator. |

The icons come from JetBrains Mono Nerd Font.

`chezmoi apply` copies the files, but GNOME keeps the list of enabled extensions in dconf. Enable each one once in the Extensions app (or with `gnome-extensions enable <uuid>`), then restart GNOME Shell (`Alt+F2`, `r` on X11).

### Agent skills

Personal skills for Claude Code and Codex live in `~/.agents/skills` (source: `dot_agents/skills/`), which Codex reads directly. Claude Code gets them through symlinks in `~/.claude/skills` (source: `dot_claude/skills/symlink_*.tmpl`). Invoke with `/<name>` in Claude Code or `$<name>` in Codex, or just describe the task.

| **Skill**                        | **What it does**                                                                                              | **When to use**                                                              | **Source**                                                      |
|----------------------------------|---------------------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------|-----------------------------------------------------------------|
| `start-task`                     | Kicks off a Jira task: reads it with all comments, grills you with `grilling`, then creates the branch, a draft PR, a Jira comment with the PR link and a review TODO in the Logseq journal. Runs only when invoked. | When starting a new Jira task, before writing code. | own |
| `grilling`                       | Interviews you in rounds of numbered questions, each with a recommended answer, until no decision is left open. `/grill-me` is a shortcut to it. | To stress-test a plan, design or task understanding. | [mattpocock/skills](https://github.com/mattpocock/skills) (MIT) |
| `grill-me`                       | Shortcut that calls `grilling`. Runs only when invoked.                                                       | Same as `grilling`, typed as `/grill-me`.                                    | [mattpocock/skills](https://github.com/mattpocock/skills) (MIT) |
| `verification-plan`              | Lists what must be true after a change, how each point could fail with green tests, and the evidence to prove it; runs the plan at the end. | Before non-trivial features, fixes, data migrations or integrations.        | own                                                             |
| `verification-before-completion` | Requires running the checks and reading the output before claiming something is done, fixed or passing.      | Before saying "done", committing or opening a PR.                           | [obra/superpowers](https://github.com/obra/superpowers) (MIT)   |
| `systematic-debugging`           | Root cause before any fix: reproduce, trace the data, test one hypothesis at a time, then fix with a test.    | Any bug, failing test or unexpected behavior.                               | [obra/superpowers](https://github.com/obra/superpowers) (MIT)   |
| `refactor-sweep`                 | Reviews several merged commits/PRs together for leftovers, duplication, silent behavior changes and test gaps. | After a refactor or a series of PRs in the same area, or before a big deploy. | own                                                           |
| `security-audit`                 | PHP/Laravel security audit focused on exploitable issues, mainly one account reaching another's data.         | Dedicated security reviews or before releasing a sensitive area.            | own                                                             |
| `explain-diff`                   | Explains a diff, branch or PR in an interactive HTML page (background, intuition, code walkthrough) that ends with a 5-question quiz. Saves to `~/Documents/explain-diff/`. | Before asking for review, to check you understand the change. | adapted from [Geoffrey Litt's gist](https://gist.github.com/geoffreylitt/a29df1b5f9865506e8952488eac3d524) |
| `simulador`                      | Builds an interactive HTML page to play with one rule of the system: pick a case, guess, see the result step by step. The model is checked against the real code. Saves to `~/Documents/explain-diff/`. | To understand a tricky behavior, a review comment or the difference between solutions. | own, inspired by [Geoffrey Litt](https://www.geoffreylitt.com/2026/07/02/understanding-is-the-new-bottleneck) |
| `simplify`                       | Simplifies recently changed code without changing behavior, one change at a time with tests. Codex only (Claude Code ships its own `/simplify`). | After a feature works but the code feels heavy.                  | own                                                             |
| `agent-browser`                  | Drives a separate Chrome from the CLI: navigate, click, fill, screenshot, list the API calls a screen makes, record HAR, mock responses. CLI installed via mise. | To explore or validate front-end behavior, mainly which endpoints a screen calls. Local/staging only. | [vercel-labs/agent-browser](https://github.com/vercel-labs/agent-browser) (Apache-2.0, modified) |
| `humanizer`                      | Rewrites AI-sounding text so it reads like a person wrote it, without changing the facts.                     | Docs, PR descriptions, posts or messages that sound generated.              | [blader/humanizer](https://github.com/blader/humanizer) v3.1.0 (MIT) |
| `reflect`                        | Reads recent Claude Code sessions, finds repeated manual work and suggests the lightest fix, or none.        | Occasionally (e.g. monthly) to tune skills, instructions and settings.      | adapted from [oh-my-opencode-slim](https://github.com/alvinunreal/oh-my-opencode-slim) (MIT) |

`start-task` writes to the Logseq graph set in `logseqDir` (asked once by `chezmoi init`, stored in `~/.config/chezmoi/chezmoi.toml`, default `~/Documents/Notes`).

#### `agent-browser` examples

```bash
# Which endpoints does this screen call?
agent-browser open http://localhost:8000/envios
agent-browser snapshot                            # element refs like @e5
agent-browser click @e5
agent-browser network requests --type xhr,fetch   # method, URL, status
agent-browser network request <id>                # headers and body

# Record a flow, response bodies included
agent-browser network har start
agent-browser network har stop /tmp/fluxo.har

# See how the front end reacts before the endpoint exists
agent-browser network route "**/api/v2/envios" --body '{"data": [], "total": 0}'   # always status 200
agent-browser network route "**/api/v2/checkout" --abort                          # network failure
agent-browser close
```
