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
