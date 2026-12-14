"""
Athena Mission Control ko Windows ke saath auto-start karata hai (Task Scheduler se).

  python install_startup.py install           # login par apne aap chalu (normal user)
  python install_startup.py install --admin   # elevated (Administrator terminal se chalao)
  python install_startup.py status
  python install_startup.py uninstall
  python install_startup.py install --dry-run # sirf PowerShell script print karta hai

--admin kab chahiye: admin/elevated windows (jaise Task Manager) ko close karne ya unka
preview dikhane ke liye launcher ko bhi elevated chalana padta hai.
"""
import argparse
import os
import subprocess
import sys

TASK_NAME = "AthenaMissionControl"
SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "touchpad_launcher.py")


def ps_quote(text):
    return "'" + text.replace("'", "''") + "'"


def pythonw_path():
    exe = sys.executable
    folder, name = os.path.split(exe)
    candidate = os.path.join(folder, "pythonw.exe")
    return candidate if os.path.exists(candidate) or not name.lower().startswith("python") else exe


def run_ps(script):
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True, text=True,
    )


def install_script(admin):
    exe = pythonw_path()
    run_level = "Highest" if admin else "Limited"
    return "\n".join([
        f"$action = New-ScheduledTaskAction -Execute {ps_quote(exe)} "
        f"-Argument {ps_quote(chr(34) + SCRIPT + chr(34))} "
        f"-WorkingDirectory {ps_quote(os.path.dirname(SCRIPT))}",
        "$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME",
        "$trigger.Delay = 'PT10S'",
        # laptop: battery par bhi chale aur band na ho, time limit nahi
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -StartWhenAvailable "
        "-MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero)",
        f"$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME "
        f"-LogonType Interactive -RunLevel {run_level}",
        f"Register-ScheduledTask -TaskName {ps_quote(TASK_NAME)} -Action $action "
        "-Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null",
        f"Start-ScheduledTask -TaskName {ps_quote(TASK_NAME)}",
    ])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["install", "uninstall", "status"])
    ap.add_argument("--admin", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.command == "install":
        if not os.path.exists(SCRIPT):
            sys.exit(f"touchpad_launcher.py nahi mili: {SCRIPT}")
        script = install_script(args.admin)
        if args.dry_run:
            print(script)
            return
        r = run_ps(script)
        if r.returncode != 0:
            print(r.stderr.strip() or r.stdout.strip())
            if args.admin:
                print("--admin ke liye terminal ko 'Run as administrator' se kholo.")
            sys.exit(1)
        print("Installed. Ab login par apne aap chalega (abhi bhi start ho gaya hai).")
        print("Tray me icon dikhega; log: mission_control.log")

    elif args.command == "uninstall":
        run_ps(f"Stop-ScheduledTask -TaskName {ps_quote(TASK_NAME)} -ErrorAction SilentlyContinue")
        r = run_ps(f"Unregister-ScheduledTask -TaskName {ps_quote(TASK_NAME)} -Confirm:$false")
        print("Removed." if r.returncode == 0 else (r.stderr.strip() or "Task nahi mila."))

    else:
        r = run_ps(f"Get-ScheduledTask -TaskName {ps_quote(TASK_NAME)} | "
                   "Get-ScheduledTaskInfo | Format-List TaskName,LastRunTime,LastTaskResult")
        print(r.stdout.strip() or "Installed nahi hai.")


if __name__ == "__main__":
    main()