# Scheduling unattended runs

`jobpilot run --yes` asks no questions: it uses the `search:` defaults from `config.yaml`, drafts
emails, skips the review prompt, and sends only jobs that meet `sending.auto_approve_min_score`.
A file lock (`data/jobpilot.lock`) stops two runs overlapping, so an overrunning job is safe.

**Before scheduling:**

1. `uv run jobpilot doctor` is all green.
2. A manual `uv run jobpilot run` worked end to end in dry-run mode.
3. `sending.auto_approve_min_score` is set (for example `85`). Without it nothing is approved
   automatically and a scheduled run only drafts.
4. For real sending, add `--live` (or set `sending.dry_run: false`). The `daily_cap` still applies.

## Windows Task Scheduler

Run once in PowerShell (adjust the folder; the time is 09:00 daily):

```powershell
$dir = "D:\Github\jobpilot"
$action = New-ScheduledTaskAction -Execute "uv" -Argument "run jobpilot run --yes --live" -WorkingDirectory $dir
$trigger = New-ScheduledTaskTrigger -Daily -At 9am
Register-ScheduledTask -TaskName "jobpilot" -Action $action -Trigger $trigger
```

If `uv` is not on the task's PATH, use its full path (`where.exe uv`) or
`python -m uv`. Check results in `data\logs\jobpilot.log` and `data\applications.xlsx`.
Remove the task with `Unregister-ScheduledTask -TaskName jobpilot`.

## cron (Linux and macOS)

`crontab -e`, then add (weekdays at 09:00):

```cron
0 9 * * 1-5 cd /path/to/jobpilot && /usr/local/bin/uv run jobpilot run --yes --live >> data/logs/cron.log 2>&1
```

Use the full path to `uv` (`which uv`); cron has a minimal PATH.

## Using another profile

Put `--profile NAME` before the subcommand: `uv run jobpilot --profile alice run --yes --live`.
