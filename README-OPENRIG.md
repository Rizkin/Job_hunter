# Building job-hunter with OpenRig (Windows laptop, WSL2, Cursor)

> Status: this file describes an earlier plan in which OpenRig built the app. Decided
> since: Claude Code builds the app and OpenRig runs it (see `OPENRIG-RUNTIME.md`).
> This file will be rewritten for the runtime team in Phase 2 of that plan.

Validated against @openrig/cli 0.6.0 and Pi 0.87.1: `rig spec preflight`
passes and all three seats launch with their roles.

## 1. Machine setup (skip if done for perp-radar)
- PowerShell (admin): `wsl --install -d Ubuntu`, reboot.
- Copy `windows/wslconfig.txt` to `C:\Users\<you>\.wslconfig`, then `wsl --shutdown`.
- Cursor: Command Palette → "WSL: Connect to WSL". Everything below runs in Ubuntu.

```bash
sudo apt update && sudo apt install -y tmux git build-essential curl libreoffice-writer
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash
source ~/.bashrc && nvm install 22
curl -LsSf https://astral.sh/uv/install.sh | sh
npm install -g @openrig/cli @earendil-works/pi-coding-agent
```
Keep the project at `~/code/job-hunter` (Linux filesystem, not `/mnt/c`).
Copy it over from Windows (includes your git-ignored profile files):
```bash
mkdir -p ~/code && cp -r /mnt/d/Job_hunter ~/code/job-hunter && cd ~/code/job-hunter
```

## 2. API keys (OpenRouter, Anthropic, OpenAI: any mix)
Each build seat can run on any of the three providers. Create only the keys
for the providers you'll use, each with a spend limit:
- **build keys** (~$15 total): used by the three OpenRig agents.
- **runtime keys** ($5 each): used by the app itself; go in `.env` later.

```bash
cat >> ~/.bashrc <<'KEYS'
export OPENROUTER_API_KEY=<build key>   # if any seat uses openrouter/
export ANTHROPIC_API_KEY=<build key>    # if any seat uses anthropic/
export OPENAI_API_KEY=<build key>       # if any seat uses openai/
KEYS
source ~/.bashrc
rig config set recovery.provider_auth_env_allowlist OPENROUTER_API_KEY,ANTHROPIC_API_KEY,OPENAI_API_KEY
```
(Check the allowlist format with `rig config --help` if it rejects the list.)

## 3. Pick build models
```bash
pi --list-models openrouter; pi --list-models anthropic; pi --list-models openai
scripts/set-models.sh <owner> <resume> <reviewer>
# e.g. scripts/set-models.sh anthropic/<claude-model> anthropic/<claude-model> openai/<gpt-model>
```
Owner and resume: strong coding model. Reviewer: a different model family.
Re-run the script any time to switch providers.

## 4. Fill in your inputs (can be done while the agents build)
Copy each `profile/*.example.yaml` and `config/*.example.yaml` to the name
without `.example` and fill them in. Put your resume at
`profile/base_resume.docx`. These are git-ignored and the agents are told
not to read them.

## 5. Launch
```bash
cd ~/code/job-hunter
git init && git add -A && git commit -m "rig + spec"
rig daemon start --no-kernel
rig spec preflight rig.yaml
rig up rig.yaml
rig ps --nodes --rig job-hunter
rig send build-owner@job-hunter "Start M0 from PROJECT.md. Keep STATUS.md current and dispatch M2 to build-resume once the LLM client and loaders exist."
```

## 6. Running in the background
The agents run in tmux sessions under the rig daemon, so you can close
Cursor and the terminal; they keep working. Requirements:
- Laptop awake and plugged in (Windows: Power settings → sleep "Never" on AC).
- WSL stays up while the daemon runs. Don't run `wsl --shutdown`.
- Check in any time from a new Ubuntu terminal (commands below).
- Spend is capped by the provider key limits from step 2.

## 7. Watch and steer
- `cat STATUS.md` (see "Needs human" at the top)
- `rig tui`, `rig queue list`, `rig capture qa-reviewer@job-hunter --lines 60`
- `rig send build-owner@job-hunter "..."`

## 8. When M5 lands (browser automation)
```bash
cd ~/code/job-hunter && uv run playwright install --with-deps chromium
```
The browser window opens through WSLg, which is built into Windows 11. If a
browser window doesn't appear, tell me your Windows version.

## 9. Stop
```bash
rig down job-hunter --snapshot && rig daemon stop
```
