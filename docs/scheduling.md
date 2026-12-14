# Unattended Scheduling Guide

Use `jobpilot run --yes` for scheduled runs so no interactive prompts block execution.

> **Safety reminder:** `jobpilot run --yes` still runs in **dry-run** mode unless you pass `--live` (or set `sending.dry_run: false` in `config.yaml`). For unattended sending, also configure `sending.auto_approve_min_score` (for example `85`) in `config.yaml`, because `--yes` skips interactive review.

## Windows Task Scheduler

1. Open **Task Scheduler** (`taskschd.msc`) → **Create Task...**
2. **General**:
   - Name: `jobpilot-daily`
   - Select **Run whether user is logged on or not** (optional) or **Run only when user is logged on**.
3. **Triggers**:
   - Click **New...** → **Daily** at your preferred time (e.g., `09:00`).
4. **Actions**:
   - Action: **Start a program**
   - Program/script: `C:\Users\SAROSE\AppData\Local\Programs\Python\Python312\python.exe` (or `uv.exe` if on `PATH`)
   - Add arguments: `-m uv run jobpilot run --yes --live` (omit `--live` for dry-run)
   - Start in: `D:\Github\JobPilot`
5. **Settings**:
   - Check **Do not start a new instance** (in addition to `jobpilot`'s built-in `data/jobpilot.lock`).

Or create it from PowerShell:
```powershell
schtasks /Create /TN "JobPilotDaily" /TR "cmd /c cd /d D:\Github\JobPilot && python -m uv run jobpilot run --yes --live" /SC DAILY /ST 09:00
```

## Linux / macOS (cron)

Edit your crontab with `crontab -e` and add:

```cron
0 9 * * 1-5 cd /path/to/jobpilot && uv run jobpilot run --yes --live >> data/logs/cron.log 2>&1
```

To reuse the filters from your last interactive `jobpilot run` instead of `config.yaml` defaults, add `--last`:

```cron
0 9 * * 1-5 cd /path/to/jobpilot && uv run jobpilot run --last --yes --live >> data/logs/cron.log 2>&1
```

## Using another profile

Put `--profile NAME` before the subcommand: `uv run jobpilot --profile alice run --yes --live`.

## Continuous mode (`watch`)

`jobpilot watch` runs one full cycle, waits, and repeats until you press **Ctrl+C**:

```bash
uv run jobpilot watch --interval 30
```

- `--interval` is minutes between cycles (minimum 5). Each source also has its own wait, set with
  `min_interval_minutes` in `config.yaml`, so LinkedIn is not fetched every cycle.
- Dry-run is the default. `--live` sends for real, and with `sending.auto_approve_min_score` set the
  command asks you to type `yes` first, because those emails go out without review.
- A cycle is skipped while another `jobpilot` command holds `data/jobpilot.lock`. A failing cycle is
  logged and the loop continues, backing off after repeated failures.
- Settings are read at start-up, so restart `watch` after editing `config.yaml`.
- `--cycles N` stops after N cycles, which is handy for testing.

For a long-running machine, keep the window open or start `watch` from Task Scheduler at logon.
