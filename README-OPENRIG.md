# Running job-hunter with OpenRig (WSL2)

Claude Code builds the app; this OpenRig team **runs** it. Design and decisions:
`OPENRIG-RUNTIME.md`. The five seats (scout, screener, tailor, critic, answers) are defined in
`rig.yaml`; each one's instructions are `rig/agents/<seat>/guidance/role.md`; the hard rules
are in `rig/CULTURE.md`. Seats use the app only through `uv run jh ...` commands.

Everything below runs in **Ubuntu on WSL2**. Windows is for viewing the results.

> Status: preflight and `rig up` passed on OpenRig 0.6.2 and all five seats launched and waited
> for work. Queue commands used by the seats: `rig queue claim`, `handoff-and-complete`, `create`,
> `update --state done --closure-reason ...`. Not yet exercised with real work: that is the pilot.

## 1. Machine setup (once)
- PowerShell (admin): `wsl --install -d Ubuntu`, reboot.
- Copy `windows/wslconfig.txt` to `C:\Users\<you>\.wslconfig`, then `wsl --shutdown`.

```bash
sudo apt update && sudo apt install -y tmux git build-essential curl libreoffice-writer
curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.3/install.sh | bash
source ~/.bashrc && nvm install 22
curl -LsSf https://astral.sh/uv/install.sh | sh
npm install -g @openrig/cli @earendil-works/pi-coding-agent
```
(`scripts/wsl-bootstrap.sh` does the user-level part of this; the `apt` line needs sudo.)

## 2. Put the project on the Linux filesystem
SQLite is unreliable on `/mnt/d`, so the runtime home is `~/code/job-hunter`.
```bash
mkdir -p ~/code && cp -r /mnt/d/Job_hunter ~/code/job-hunter && cd ~/code/job-hunter
git checkout main && git pull        # or the branch you are testing
uv sync
uv run playwright install --with-deps chromium     # headless form reading for the answers seat
```
The `cp` brings your git-ignored files (`profile/*.yaml`, `config/settings.yaml`,
`profile/base_resume.docx`). Check them: `uv run jh db migrate && uv run jh doctor`.
`jh doctor` also checks the rig: five seats, model ids set, tailor and critic from different
vendors.

When you change profile or settings on Windows, copy them over again; the two copies are
independent.

## 3. One OpenRouter key with a $5 limit
Create the key on openrouter.ai with a $5 credit limit, then:
```bash
echo 'export OPENROUTER_API_KEY=<your key>' >> ~/.bashrc && source ~/.bashrc
rig config set recovery.provider_auth_env_allowlist OPENROUTER_API_KEY
```
(Check the allowlist syntax with `rig config --help` if it rejects it.) All five seats share
this key; the app itself makes no model calls in seat mode. A seat stops when the key runs out.

## 4. Models
`rig.yaml` already holds the models of `OPENRIG-RUNTIME.md` section 2. Confirm Pi knows them:
```bash
pi --list-models openrouter | grep -E "deepseek-v4|glm-5.3|qwen3.8"
```
To change a seat's model (your decision, CLAUDE.md rule 3):
```bash
scripts/set-models.sh <scout> <screener> <tailor> <critic> <answers>
# e.g. openrouter/deepseek/deepseek-v4.1-flash openrouter/deepseek/deepseek-v4.1-flash \
#      openrouter/deepseek/deepseek-v4-pro openrouter/z-ai/glm-5.3 openrouter/qwen/qwen3.8-flash
```
The script refuses a tailor and critic from the same vendor.

## 5. How seats are identified (`JH_SEAT`)
The app tells seats from you by the environment variable `JH_SEAT`. Instead of relying on the
rig launch to pass it, every command in each `role.md` is written as
`JH_SEAT=<seat> uv run jh ...`, so it works either way. With `JH_SEAT` set, `jh apply` can
never submit unless `apply.agent_submit: true` AND the adapter earned `auto` (see
`rig/CULTURE.md`).

## 6. Launch
```bash
cd ~/code/job-hunter
git status >/dev/null 2>&1 || (git init && git add -A && git commit -m "rig + spec")
rig daemon start --no-kernel
rig spec preflight rig.yaml
rig up rig.yaml
rig ps --nodes --rig job-hunt
```
All five seats should show as running. If preflight fails, paste its output to Claude Code.

## 7. Start work
```bash
rig send pipeline-scout@job-hunt "run discovery"
```
The scout runs discovery and hands "screen up to 20 jobs" to the screener, which hands fit
jobs to the tailor, then critic (revisions loop back to the tailor, max 2 rounds), then
answers. You can also send any seat an item directly, e.g.
`rig send pipeline-screener@job-hunt "screen up to 20 jobs"`.

If a seat gets stuck on a claim: `uv run jh score release --all` or `uv run jh tailor release --all`
returns the jobs to the queue.

## 8. Watch, review, apply
- Watch: `rig tui`, `rig queue list`, `rig capture pipeline-critic@job-hunt --lines 60`.
- Review: `uv run jh ui --no-open` in WSL, then open **http://localhost:8765** in Windows.
  Approve, reject or edit resumes there.
- Output on Windows: `\\wsl$\Ubuntu\home\<you>\code\job-hunter\output` (open
  `index.html`; one `APPLY.html` per job).
- Apply: `uv run jh pack` for portal jobs (resume, answers, search links), `uv run jh apply
  run` for company forms (supervised: you type `y`). You submit; seats don't.
- Cost: `uv run jh budget` and the OpenRouter activity page.

## 9. Daily schedule for the scout
A cron line sends the scout its job each morning (here 07:45 local time). The rig daemon must
be up (section 6) and cron running in WSL.
```bash
sudo service cron start                       # WSL without systemd; needed after each wsl --shutdown
crontab -e
# add:
45 7 * * * /bin/bash -lc 'cd ~/code/job-hunter && rig send pipeline-scout@job-hunt "run discovery"' >> ~/code/job-hunter/data/logs/cron.log 2>&1
```
Windows does not start WSL by itself. To start it for you, make a Task Scheduler task at
07:40 that runs `wsl.exe -d Ubuntu -- bash -lc "sudo service cron start; cd ~/code/job-hunter && rig daemon start --no-kernel && rig up rig.yaml"`
(add `NOPASSWD` for `service cron start` in sudoers, or enable systemd in `/etc/wsl.conf`).
Laptop awake and plugged in (Power settings: sleep "Never" on AC).

## 10. Troubleshooting (learned on the first launch, OpenRig 0.6.2)
```bash
rig down job-hunt && rig daemon stop
```

### Troubleshooting (learned on the first launch, OpenRig 0.6.2)
- **Session names.** Send to and capture the full name: `pipeline-scout@job-hunt`,
  `pipeline-screener@job-hunt`, `pipeline-tailor@job-hunt`, `pipeline-critic@job-hunt`,
  `pipeline-answers@job-hunt`. Queue destinations (`--to screener@job-hunt`) use the short form.
- **`rig ps` shows each seat twice, or `Harness launch failed: Cannot establish managed input
  target`.** Two rig records with the same name are fighting over the tmux sessions. This was
  caused by `rig down job-hunt --snapshot` followed by `rig up`, and by tmux sessions left alive
  from a previous run. Do not use `--snapshot` for a normal stop. To clean up:
  `rig daemon stop; tmux kill-server; mv ~/.openrig ~/.openrig.bak-$(date +%s); rig daemon start
  --no-kernel; rig config set recovery.provider_auth_env_allowlist OPENROUTER_API_KEY; rig up
  rig.yaml`. (Only if no other rig lives in `~/.openrig`; the rename can be undone.)
- **`rig up` says "a rig named job-hunt is already RUNNING".** Run `rig down job-hunt` first, or
  `rig ps --nodes -A` to see what exists. A failed `rig up` can leave a stale record behind.
- **A failed `rig up` (HTTP 500) may still have created the rig.** Check `rig ps --nodes --rig
  job-hunt` before running it again.
- **Git asks for the token every time.** `git config --global credential.helper store`, then
  `chmod 600 ~/.git-credentials` after the next login. Never put the token in `~/.bashrc`.
- **`~/.bashrc` syntax error.** Delete any line containing a literal placeholder such as
  `<your key>`; a key line must read `export OPENROUTER_API_KEY=sk-or-...`.
- **`rig whoami` fails in a normal shell.** Expected; it only works inside a seat.
