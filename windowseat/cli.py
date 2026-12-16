"""The `windowseat` command: AI accounts, roles and test calls."""

import argparse
import sys

import keyring.errors
from ruamel.yaml.comments import CommentedMap

from . import config as cfg
from . import keys, llm, platforms, usage
from .platforms import Field, Platform

# --- Prompts (patched in tests) ----------------------------------------------------------------


def prompt(text: str, default: str | None = None, optional: bool = False) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        value = input(f"{text}{suffix}: ").strip()
        if value:
            return value
        if default is not None:
            return default
        if optional:
            return ""
        print("  A value is needed.")


def secret(text: str) -> str:
    import getpass
    return getpass.getpass(f"{text} (hidden): ").strip()


def choose(text: str, options: list[str]) -> int:
    print(text)
    for i, option in enumerate(options, 1):
        print(f"  {i:>2}. {option}")
    while True:
        raw = input("Pick a number: ").strip()
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return int(raw) - 1
        print("  Type one of the numbers above.")


def yes(text: str, default: bool = False) -> bool:
    raw = input(f"{text} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
    return default if not raw else raw.startswith("y")


# --- Helpers -----------------------------------------------------------------------------------


def _load(args):
    file = cfg.path(args.config)
    return file, cfg.load(file)


def _account(data, name: str) -> dict:
    if name not in data["accounts"]:
        raise SystemExit(f"No account called {name}. See: windowseat ai list")
    return data["accounts"][name] or CommentedMap()


def _model_for(data, name: str, account: dict, model: str | None) -> str:
    if model:
        return model
    if account.get("model"):
        return str(account["model"])
    for entries in (data.get("roles") or {}).values():
        for entry in entries or []:
            acc, _, m = str(entry).partition(":")
            if acc == name and m:
                return m
    raise SystemExit(f"No model known for {name}. Add --model PROVIDER/MODEL.")


def _env_taken(data, env: str | None, me: str) -> bool:
    """Only the first account of a platform falls back to its environment variable."""
    if not env:
        return False
    return any(n != me and (a or {}).get("secrets") and env in (a.get("secrets") or {}).values()
               for n, a in data["accounts"].items())


def _ask_setting(f: Field, current: str | None = None) -> str:
    value = prompt(f.prompt, current or f.default, f.optional)
    if f.name == "api_base" and value:
        while True:
            try:
                return llm.check_url(value)
            except ValueError as exc:
                print(f"  {exc}")
                value = prompt(f.prompt, current or f.default, f.optional)
    return value


def _ask_secret(name: str, f: Field, keep: bool = False) -> bool:
    """Ask for one secret and save it. Returns False if left empty (optional or kept)."""
    while True:
        value = secret(f"{f.prompt}" + (" (Enter keeps the saved one)" if keep else ""))
        if not value:
            if keep or f.optional:
                return False
            print("  A value is needed.")
            continue
        try:
            keys.save(name, f.name, value)
            return True
        except ValueError as exc:
            print(f"  {exc}")


def _print_test(name: str, result: dict) -> None:
    if not result.get("ok"):
        print(f"FAIL  {name}  {result.get('model')}: {result.get('error')}")
        return
    print(f"OK    {name}  {result['model']}  {result['seconds']} s")
    print("      sign-in       ok")
    print("      tool calling  ok")
    print(f"      vision        {'ok' if result['vision'] else 'no (text only: uses the UI tree, never screenshots)'}")
    print(f"      usage numbers {'reported' if result['usage'] else 'not reported (counts shown with ~)'}")


def _run_test(data, file, name: str, model: str) -> dict:
    meter = usage.Meter()
    result = llm.test_account(data, name, model, meter)
    _print_test(name, result)
    if meter.steps:
        print(f"      test cost     {meter.line()}")
        usage.record(meter, name, model)
    stored = {k: v for k, v in result.items() if v is not None}
    data["accounts"][name]["tested"] = CommentedMap(stored)
    cfg.save(data, file)
    return result


# --- ai add / update / remove ------------------------------------------------------------------


def _other_platform() -> tuple[Platform, list[Field]]:
    print("Any LiteLLM provider works: https://docs.litellm.ai/docs/providers")
    prefix = prompt("LiteLLM prefix (e.g. mistral, groq, together_ai)").strip("/")
    fields = []
    for f in [s.strip() for s in prompt("Secret fields, comma separated", "api_key", True).split(",") if s.strip()]:
        fields.append(Field(f, f, secret=True))
    for f in [s.strip() for s in prompt("Plain settings, comma separated (e.g. api_base)", "", True).split(",")
              if s.strip()]:
        fields.append(Field(f, f))
    return Platform(platforms.OTHER, "Other", prefix, None, ()), fields


def cmd_add(args) -> int:
    file, data = _load(args)
    ids = list(platforms.PLATFORMS) + [platforms.OTHER]
    pid = args.platform
    if pid and pid not in ids:
        raise SystemExit(f"Unknown platform '{pid}'. Pick one of: {', '.join(ids)}")
    if not pid:
        labels = [platforms.PLATFORMS[i].label for i in ids[:-1]] + ["Other (any LiteLLM provider)"]
        pid = ids[choose("Which platform?", labels)]

    if pid == platforms.OTHER:
        platform, fields = _other_platform()
        signin = None
    else:
        platform = platforms.PLATFORMS[pid]
        if platform.note:
            print(f"Note: {platform.note}")
        signin = platform.signins[0] if len(platform.signins) == 1 else \
            platform.signins[choose("How do you sign in?", [s.label for s in platform.signins])]
        if signin.note:
            print(f"Note: {signin.note}")
        fields = list(signin.fields)

    name = args.name or prompt("Name for this account", pid if pid not in data["accounts"] else None)
    while name in data["accounts"] or ":" in name:
        print(f"  '{name}' is taken or has a ':'. Pick another, or use: windowseat ai update {name}")
        name = prompt("Name for this account")

    account = CommentedMap()
    account["platform"] = pid if pid != platforms.OTHER else platform.prefix
    if signin and signin.login:
        account["login"] = signin.login
    settings, secrets = CommentedMap(), CommentedMap()

    if platform.regions:
        region = platform.regions[0] if len(platform.regions) == 1 else \
            platform.regions[choose(f"Which region is your key for? {platforms.REGION_HINT}",
                                    [f"{r.label}  {r.api_base or ''}".rstrip() for r in platform.regions])]
        settings["api_base"] = region.api_base or _ask_setting(Field("api_base", "URL from your console"))

    saved_secrets = []
    try:
        for f in fields:
            if f.secret:
                if _ask_secret(name, f):
                    saved_secrets.append(f.name)
                    secrets[f.name] = None if _env_taken(data, f.env, name) else f.env
            else:
                value = _ask_setting(f)
                if value:
                    settings[f.name] = value
        if secrets:
            account["secrets"] = secrets
        if settings:
            account["settings"] = settings

        default_model = platform.example
        hint = f"{platform.prefix}/..."
        model = prompt(f"Model to test with ({hint})", default_model)
        if "/" not in model:
            model = f"{platform.prefix}/{model}"
        account["model"] = model
        data["accounts"][name] = account
        cfg.save(data, file)
    except (KeyboardInterrupt, EOFError):
        for f in saved_secrets:
            keys.remove(name, f)
        print("\nCancelled. Nothing saved.")
        return 1

    print(f"Saved {name}. Secrets are in Credential Manager; settings in {file}.")
    print("Testing...")
    result = _run_test(data, file, name, model)
    if not result.get("ok"):
        print(f"The account is saved, but the test failed. Fix it with: windowseat ai update {name}")
        return 1
    if not (data.get("roles") or {}).get("fast"):
        if yes(f"Use {name}:{model} for normal steps (role 'fast')?", True):
            data["roles"]["fast"] = [f"{name}:{model}"]
            cfg.save(data, file)
    else:
        print(f"To use it: windowseat use fast {name}:{model}")
    return 0


def cmd_update(args) -> int:
    file, data = _load(args)
    account = _account(data, args.name)
    platform = platforms.guess(account)
    secrets = account.get("secrets") or CommentedMap()
    settings = account.get("settings") or CommentedMap()
    print(f"Updating {args.name}. Press Enter to keep a value.")
    for field, env in list(secrets.items()):
        known = keys.saved(args.name, field)
        f = Field(field, field, secret=True, env=env)
        _ask_secret(args.name, f, keep=known)
    for field, value in list(settings.items()):
        if platform and platform.regions and field == "api_base" and len(platform.regions) > 1:
            options = [f"{r.label}  {r.api_base or '(type the URL)'}" for r in platform.regions] + \
                      [f"Keep {value}"]
            pick = choose(f"Region? {platforms.REGION_HINT}", options)
            if pick < len(platform.regions):
                region = platform.regions[pick]
                settings[field] = region.api_base or _ask_setting(Field("api_base", "URL from your console"))
            continue
        settings[field] = _ask_setting(Field(field, field), str(value))
    account["model"] = prompt("Model to test with", str(account.get("model") or "") or None)
    cfg.save(data, file)
    print("Saved. Testing...")
    return 0 if _run_test(data, file, args.name, str(account["model"])).get("ok") else 1


def cmd_remove(args) -> int:
    file, data = _load(args)
    account = _account(data, args.name)
    if not args.yes and not yes(f"Remove {args.name} and delete its saved keys?"):
        print("Nothing removed.")
        return 1
    for field in (account.get("secrets") or {}):
        keys.remove(args.name, field)
    dropped = []
    for role, entries in (data.get("roles") or {}).items():
        keep = [e for e in entries or [] if not str(e).startswith(f"{args.name}:")]
        if len(keep) != len(entries or []):
            dropped.append(role)
            data["roles"][role] = keep
    del data["accounts"][args.name]
    cfg.save(data, file)
    print(f"Removed {args.name} and its saved keys.")
    for role in dropped:
        left = data["roles"][role]
        print(f"  Role '{role}' no longer uses it" + ("" if left else f". It is now empty: windowseat use {role} ..."))
    return 0


# --- ai list / test / models -------------------------------------------------------------------


def cmd_list(args) -> int:
    _, data = _load(args)
    if not data["accounts"]:
        print("No accounts yet. Add one: windowseat ai add")
        return 0
    for name, account in data["accounts"].items():
        account = account or {}
        platform = platforms.guess(account)
        settings = account.get("settings") or {}
        if account.get("login"):
            signin = f"{account['login']} login"
        elif account.get("secrets"):
            parts = []
            for field, env in account["secrets"].items():
                where = "saved" if keys.saved(name, field) else (f"from {env}" if env and keys.get(name, field, env)
                                                                  else "MISSING")
                parts.append(f"{field} {where}")
            signin = ", ".join(parts)
        elif settings.get("aws_profile_name"):
            signin = f"aws profile {settings['aws_profile_name']}"
        elif platform and platform.id == "copilot":
            signin = "GitHub login"
        elif platform and platform.id == "vertex":
            signin = "gcloud login"
        else:
            signin = "none"
        url = settings.get("api_base") or "platform default"
        tested = account.get("tested") or {}
        last = "never tested" if not tested else \
            f"{'ok' if tested.get('ok') else 'FAILED'} {tested.get('at', '')}" + \
            ("" if not tested.get("ok") else f", tools ok, vision {'ok' if tested.get('vision') else 'no'}")
        print(f"{name}")
        print(f"    platform  {platform.label if platform else account.get('platform', '?')}")
        print(f"    sign-in   {signin}")
        print(f"    url       {url}")
        print(f"    model     {account.get('model', '-')}")
        print(f"    test      {last}")
    roles = data.get("roles") or {}
    if roles:
        print("Roles")
        for role, entries in roles.items():
            print(f"    {role:<6} {' -> '.join(map(str, entries or [])) or '(none)'}")
    return 0


def cmd_test(args) -> int:
    file, data = _load(args)
    if args.all:
        names = list(data["accounts"])
        if not names:
            print("No accounts yet. Add one: windowseat ai add")
            return 1
    elif args.name:
        names = [args.name]
    else:
        raise SystemExit("Name an account, or use --all.")
    failed = 0
    for name in names:
        account = _account(data, name)
        try:
            model = _model_for(data, name, account, args.model if not args.all else None)
        except SystemExit as exc:
            print(f"SKIP  {name}: {exc}")
            failed += 1
            continue
        failed += not _run_test(data, file, name, model).get("ok")
    return 1 if failed else 0


def cmd_models(args) -> int:
    _, data = _load(args)
    account = _account(data, args.name)
    try:
        models, live = llm.list_models(args.name, account)
    except llm.NotReady as exc:
        raise SystemExit(str(exc)) from None
    if not models:
        print("This platform doesn't list models. Copy the exact name from its console.")
        return 0
    print("From the platform:" if live else "Known to LiteLLM (your account may not have all of them):")
    for m in models:
        print(f"  {m}")
    return 0


# --- use / ask / usage -------------------------------------------------------------------------


def cmd_use(args) -> int:
    file, data = _load(args)
    try:
        name, model = llm.split(args.entry)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    _account(data, name)
    entry = f"{name}:{model}"
    roles = data["roles"]
    if args.fallback:
        current = [e for e in (roles.get(args.role) or []) if e != entry]
        roles[args.role] = current + [entry]
    else:
        roles[args.role] = [entry]
    cfg.save(data, file)
    print(f"{args.role}: {' -> '.join(roles[args.role])}")
    if len(roles[args.role]) > 1 and len({llm.split(e)[0] for e in roles[args.role]}) > 1:
        print("Note: a fallback on another account sends the same content to a second company. "
              "Use only if both are approved.")
    return 0


def _draw(meter: usage.Meter) -> None:
    sys.stderr.write(f"\r  {meter.line():<70}")
    sys.stderr.flush()


def cmd_ask(args) -> int:
    _, data = _load(args)
    limits = data.get("usage") or {}
    meter = usage.Meter(stop_at=limits.get("stop_job_tokens"), on_change=usage.Throttle(_draw))
    text = " ".join(args.text)
    try:
        message = llm.ask(data, args.role, [{"role": "user", "content": text}], meter=meter)
    except usage.LimitReached as exc:
        sys.stderr.write("\r" + " " * 74 + "\r")
        print(f"Paused: {exc} Raise usage.stop_job_tokens to go on.")
        return 2
    except llm.NoModelWorked as exc:
        sys.stderr.write("\r" + " " * 74 + "\r")
        print(exc)
        return 1
    finally:
        if meter.steps:
            usage.record(meter, meter.account or "?", meter.model or "?")
    sys.stderr.write("\r" + " " * 74 + "\r")
    print(message.content or "")
    print(f"[{meter.model}] {meter.line()}")
    warn = limits.get("warn_job_tokens")
    if warn and meter.total >= warn:
        print(f"Warning: this job used {meter.total:,} tokens (warning limit {warn:,}).")
    return 0


def cmd_usage(args) -> int:
    totals = usage.today()
    if not totals["by"]:
        print("No calls today.")
        return 0
    cost = usage.money(totals["cost"]) + (" + some at unknown price" if totals["unknown"] else "")
    print(f"Today: {totals['input']:,} in · {totals['output']:,} out · {cost}")
    for key, row in totals["by"].items():
        print(f"  {key}: {row['calls']} calls, {row['input']:,} in · {row['output']:,} out")
    return 0


# --- run / app / undo / routines / speed / connect / admin --------------------------------------


def _mail(data):
    from .connect import Mail
    cfg = data.get("connections") or {}
    if cfg.get("email", "none") == "none" and cfg.get("calendar", "none") == "none":
        return None
    return Mail(cfg)


def run_job(data, text: str, ui, routine: dict | None = None, hands=None, kill=None, activity=None):
    from .agent import Agent
    agent = Agent(data, ui, hands=hands, kill=kill, activity=activity, mail=_mail(data))
    return agent.run(text, routine)


def _print_report(report) -> None:
    print("\n" + ("Done: " if report.done else "Not finished: ") + report.summary)
    if report.not_done:
        print("Not done: " + report.not_done)
    if report.reported:
        print("Reported (ignored): " + report.reported)
    if report.stopped:
        print("Stopped: " + report.stopped)
    print(f"Tokens: {report.usage}")


def cmd_run(args) -> int:
    from . import routines
    from .agent import ConsoleUI
    from .safety import Activity, KillSwitch
    _, data = _load(args)
    text = " ".join(args.text)
    kill = KillSwitch()
    activity = Activity(kill)
    if activity.start():
        print("Esc twice stops everything. Moving the mouse or typing pauses.")
    routine = None
    found = routines.match(text)
    if found and found[0] == "run":
        routine = found[1]
        text = routine["goal"]
    report = run_job(data, text, ConsoleUI(activity), routine, kill=kill, activity=activity)
    activity.stop()
    _print_report(report)
    if args.save_as and report.done:
        print(f"Saved routine: {routines.save(args.save_as, text, report.steps)}")
    return 0 if report.done else 1


def cmd_app(args) -> int:
    from .ui.app import main as app_main
    return app_main(args.config)


def cmd_undo(args) -> int:
    from . import files
    last = files.last_job()
    if not last:
        print("No file changes to undo.")
        return 0
    if not args.yes and not yes(f"Undo the file changes from job {last.stem}?"):
        return 1
    restored = files.undo(last)
    print(f"Restored {len(restored)} item(s).")
    return 0


def cmd_routine(args) -> int:
    from . import routines
    if args.action == "list":
        items = routines.names()
        for r in items:
            print(f"{r['name']}: {r['goal']}  ({len(r['steps'])} steps, saved {r['saved']})")
        if not items:
            print('No routines yet. After a job works: windowseat run "..." --save-as NAME')
        return 0
    if args.action == "remove":
        routines.remove(args.name)
        print(f"Removed {args.name}.")
        return 0
    from .agent import ConsoleUI
    _, data = _load(args)
    routine = routines.load(args.name)
    report = run_job(data, routine["goal"], ConsoleUI(), routine)
    _print_report(report)
    return 0 if report.done else 1


def cmd_speed(args) -> int:
    rows = usage.speed()
    if not rows:
        print("No steps logged yet. Run a few jobs first.")
        return 0
    print(f"{'account:model':<60} {'calls':>5} {'median s':>9} {'success':>8}")
    for r in rows:
        median = f"{r['median']:.2f}" if r["median"] is not None else "-"
        print(f"{r['entry']:<60} {r['calls']:>5} {median:>9} {r['success']:>7.0%}")
    if args.set_fast:
        best = usage.best(rows)
        if not best:
            print("Not enough data: each model needs 10+ steps with 90% success.")
            return 1
        file, data = _load(args)
        _account(data, best.partition(":")[0])
        data["roles"]["fast"] = [best] + [e for e in (data["roles"].get("fast") or []) if e != best]
        cfg.save(data, file)
        print(f"fast: {best}")
    return 0


def cmd_connect(args) -> int:
    from . import connect
    file, data = _load(args)
    conns = data.get("connections")
    if conns is None:
        data["connections"] = conns = CommentedMap(email="none", calendar="none")
    if args.provider == "off":
        for p in ("microsoft", "google"):
            connect.sign_out(p)
        conns["email"] = conns["calendar"] = "none"
        cfg.save(data, file)
        print("Signed out. Email and calendar go back to the screen.")
        return 0
    if args.provider == "microsoft" and not conns.get("microsoft_client_id"):
        conns["microsoft_client_id"] = prompt("Application (client) ID from your Entra app registration")
    if args.provider == "google":
        if not conns.get("google_client_id"):
            conns["google_client_id"] = prompt("OAuth client ID (Desktop app) from Google Cloud")
        if not keys.get(connect.ACCOUNT, "google_client_secret"):
            keys.save(connect.ACCOUNT, "google_client_secret", secret("OAuth client secret"))
    cfg.save(data, file)
    print("Opening the sign-in page in your browser...")
    try:
        connect.sign_in(args.provider, conns)
    except connect.NotConnected as exc:
        print(exc)
        return 1
    name = "outlook" if args.provider == "microsoft" else "gmail"
    conns["email"] = conns["calendar"] = name
    cfg.save(data, file)
    print(f"Connected {name}. Read and draft access" + (" plus send." if conns.get("allow_send") else
          ". To let it send after your yes, set connections.allow_send: true and connect again."))
    return 0


def cmd_admin_run(args) -> int:
    from . import admin
    return admin.helper(args.file, args.sha)


def cmd_forget(args) -> int:
    """Used by the uninstaller: delete saved keys, then usage history and sign-in files."""
    import shutil

    if not args.yes and not yes("Delete all saved keys and usage history?"):
        print("Nothing deleted.")
        return 1
    file = cfg.path(args.config)
    data = cfg.load(file)
    count = 0
    for name, account in data["accounts"].items():
        for field in ((account or {}).get("secrets") or {}):
            keys.remove(name, field)
            count += 1
    from . import connect
    for provider in ("microsoft", "google"):
        connect.sign_out(provider)
    keys.remove(connect.ACCOUNT, "google_client_secret")
    for item in ("usage.jsonl", "steps.jsonl", "github_copilot", "backups", "admin", "admin.log"):
        target = cfg.HOME / item
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.exists():
            target.unlink()
    print(f"Deleted {count} saved key(s) and the usage history. config.yaml is kept (it holds no secrets).")
    return 0


# --- Entry point -------------------------------------------------------------------------------


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="windowseat", description="Sit back. It flies your PC.")
    p.add_argument("--config", help="path to config.yaml")
    sub = p.add_subparsers(dest="command", required=True)

    ai = sub.add_parser("ai", help="manage AI accounts").add_subparsers(dest="action", required=True)
    a = ai.add_parser("add", help="add an account")
    a.add_argument("platform", nargs="?", help=", ".join(list(platforms.PLATFORMS) + [platforms.OTHER]))
    a.add_argument("--name")
    a.set_defaults(fn=cmd_add)
    ai.add_parser("list", help="list accounts (never shows keys)").set_defaults(fn=cmd_list)
    t = ai.add_parser("test", help="check sign-in, tool calling and vision")
    t.add_argument("name", nargs="?")
    t.add_argument("--all", action="store_true")
    t.add_argument("--model")
    t.set_defaults(fn=cmd_test)
    m = ai.add_parser("models", help="list models")
    m.add_argument("name")
    m.set_defaults(fn=cmd_models)
    u = ai.add_parser("update", help="change a key or setting")
    u.add_argument("name")
    u.set_defaults(fn=cmd_update)
    r = ai.add_parser("remove", help="remove an account and its saved keys")
    r.add_argument("name")
    r.add_argument("-y", "--yes", action="store_true")
    r.set_defaults(fn=cmd_remove)

    use = sub.add_parser("use", help="set the model for a role, e.g. use fast azure-work:azure/my-deployment")
    use.add_argument("role")
    use.add_argument("entry", help="account:provider/model")
    use.add_argument("--fallback", action="store_true", help="add after the current ones instead of replacing")
    use.set_defaults(fn=cmd_use)

    ask = sub.add_parser("ask", help="send one message and show tokens and cost")
    ask.add_argument("text", nargs="+")
    ask.add_argument("--role", default="fast")
    ask.set_defaults(fn=cmd_ask)

    sub.add_parser("usage", help="today's tokens and cost").set_defaults(fn=cmd_usage)

    run = sub.add_parser("run", help='do a job from a typed request, e.g. run "open Notepad and type hello"')
    run.add_argument("text", nargs="+")
    run.add_argument("--save-as", help="save as a routine if it works")
    run.set_defaults(fn=cmd_run)

    sub.add_parser("app", help="start the app (tray, hotkey, floating bar)").set_defaults(fn=cmd_app)

    undo = sub.add_parser("undo", help="put back the last job's file changes")
    undo.add_argument("-y", "--yes", action="store_true")
    undo.set_defaults(fn=cmd_undo)

    routine = sub.add_parser("routine", help="saved routines")
    routine.add_argument("action", choices=["list", "run", "remove"])
    routine.add_argument("name", nargs="?")
    routine.set_defaults(fn=cmd_routine)

    speed = sub.add_parser("speed", help="time per step for each model")
    speed.add_argument("--set-fast", action="store_true", help="make the fastest reliable model the fast role")
    speed.set_defaults(fn=cmd_speed)

    con = sub.add_parser("connect", help="connect email and calendar (optional)")
    con.add_argument("provider", choices=["microsoft", "google", "off"])
    con.set_defaults(fn=cmd_connect)

    helper = sub.add_parser("admin-run")  # internal: the elevated helper
    helper.add_argument("file")
    helper.add_argument("sha")
    helper.set_defaults(fn=cmd_admin_run)

    forget = sub.add_parser("forget-all", help="delete all saved keys and usage history (used by the uninstaller)")
    forget.add_argument("-y", "--yes", action="store_true")
    forget.set_defaults(fn=cmd_forget)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):  # Windows consoles default to cp1252; screen text is not
            stream.reconfigure(errors="replace")
    args = parser().parse_args(argv)
    try:
        return args.fn(args) or 0
    except KeyboardInterrupt:
        print("\nStopped.")
        return 130
    except keyring.errors.KeyringError as exc:
        print(f"Key store error ({type(exc).__name__}). On Windows, keys go to Credential Manager. "
              "Windowseat never saves keys to a plain file.")
        return 1


if __name__ == "__main__":
    sys.exit(main())
