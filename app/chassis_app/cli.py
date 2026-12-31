"""chassisctl: the commands a developer or the monthly checklist runs on the server."""
import argparse
import getpass
import json
import os
import sys

from chassis_app import auth, db, ops, release
from chassis_app.api import ensure_person_card


def _password(args):
    if args.password_env:
        value = os.environ.get(args.password_env)
        if not value:
            sys.exit(f"Set {args.password_env} first.")
        return value
    first = getpass.getpass("Password (12 or more characters): ")
    if first != getpass.getpass("Again: "):
        sys.exit("The two passwords did not match.")
    return first


def _open(create=False):
    """Only `init` makes a new store. Every other command needs one that is already there,
    so a mistyped CHASSIS_DB is an error and never a silent, empty store."""
    connection = db.connect(must_exist=not create)
    db.init(connection)
    return connection


def main(argv=None):
    parser = argparse.ArgumentParser(prog="chassisctl", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="Create an empty store.")
    add = sub.add_parser("add-person", help="Create a login for a person.")
    add.add_argument("--name", required=True)
    add.add_argument("--email", required=True)
    add.add_argument("--role", choices=["admin", "editor"], default="editor")
    add.add_argument("--password-env", help="Read the password from this environment variable.")
    reset = sub.add_parser("set-password", help="Reset a person's password and sign them out everywhere.")
    reset.add_argument("account_id")
    reset.add_argument("--password-env")
    sub.add_parser("accounts", help="List every login and agent.")
    off = sub.add_parser("deactivate", help="Switch an account off.")
    off.add_argument("account_id")
    agent = sub.add_parser("add-agent", help="Create an agent (for example Hermes) and print its key once.")
    agent.add_argument("--name", required=True)
    rotate = sub.add_parser("rotate-agent-key", help="Replace an agent's key.")
    rotate.add_argument("account_id")
    imp = sub.add_parser("import", help="Load an export from the Claude-hosted canvas into an empty store.")
    imp.add_argument("file")
    imp.add_argument("--allow-existing", action="store_true")
    imp.add_argument("--allow-missing-parents", action="store_true", help="Import even if a card names a parent that is not in the export.")
    sub.add_parser("counts", help="Count the items in the store, per collection.")
    exp = sub.add_parser("export-files", help="Write every card as a plain text file.")
    exp.add_argument("folder")
    bak = sub.add_parser("backup", help="Take a full backup of the store.")
    bak.add_argument("folder")
    res = sub.add_parser("restore", help="Replace the store with a backup. Stop Chassis first.")
    res.add_argument("backup_file")
    res.add_argument("--allow-empty", action="store_true", help="Allow a backup with no cards to replace a store that has cards.")
    for name, text in (("promote", "Move dev's code to prod after it passes its checks."),
                       ("back", "The back button: prod returns to the previous version."),
                       ("refresh-dev", "Copy prod's data into dev, so dev works on realistic cards. Stop dev first."),
                       ("status", "Show which version prod is running.")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--root", required=True, help="The folder that holds dev/ and prod/.")
        if name in ("promote", "back"):
            cmd.add_argument("--restart", help="Command that restarts prod, for example 'systemctl restart chassis-prod'.")
    serve = sub.add_parser("serve", help="Run the web server.")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8800)

    builder = sub.add_parser("serve-builder", help="Run the builder chat. Start it from the prod release, with CHASSIS_ROOT set.")
    builder.add_argument("--host", default="127.0.0.1")
    builder.add_argument("--port", type=int, default=8802)

    args = parser.parse_args(argv)
    try:
        if args.command == "init":
            _open(create=True)
            print(f"Store ready at {db.db_path()}")
        elif args.command == "add-person":
            connection = _open()
            account_id = auth.create_person(connection, name=args.name, email=args.email, role=args.role, password=_password(args))
            ensure_person_card(connection, account_id, name=args.name.strip(), email=args.email.strip().lower(), role_label="Member")
            print(f"Created {args.role} {args.name} as {account_id}")
        elif args.command == "set-password":
            auth.set_password(_open(), args.account_id, _password(args))
            print("Password changed. That person is signed out everywhere.")
        elif args.command == "accounts":
            print(json.dumps(auth.list_accounts(_open()), indent=2))
        elif args.command == "deactivate":
            auth.set_active(_open(), args.account_id, False)
            print("Account switched off.")
        elif args.command == "add-agent":
            connection = _open()
            account_id, key = auth.create_agent(connection, name=args.name)
            ensure_person_card(connection, account_id, name=args.name.strip(), email=None, role_label="Agent")
            print(f"Agent id: {account_id}\nAgent key (shown once): {key}")
        elif args.command == "rotate-agent-key":
            print(f"New key (shown once): {auth.rotate_agent_key(_open(), args.account_id)}")
        elif args.command == "import":
            written, problems = ops.import_export(_open(), args.file, allow_existing=args.allow_existing, allow_missing_parents=args.allow_missing_parents)
            print(json.dumps({"imported": written, "warnings": problems}, indent=2))
        elif args.command == "counts":
            print(json.dumps(ops.counts(_open()), indent=2))
        elif args.command == "export-files":
            print(f"Wrote {ops.export_files(_open(), args.folder)} card files to {args.folder}")
        elif args.command == "backup":
            print(f"Backup written to {ops.backup(_open(), args.folder)}")
        elif args.command == "restore":
            print(json.dumps({"restored": ops.restore(args.backup_file, db.db_path(), allow_empty=args.allow_empty)}, indent=2))
        elif args.command == "promote":
            print(json.dumps(release.promote(args.root, restart_command=args.restart), indent=2))
        elif args.command == "back":
            print(json.dumps(release.back(args.root, restart_command=args.restart), indent=2))
        elif args.command == "refresh-dev":
            print(f"Dev data refreshed at {release.refresh_dev(args.root)}")
        elif args.command == "status":
            print(json.dumps(release.status(args.root), indent=2))
        elif args.command == "serve":
            import uvicorn
            db.connect(must_exist=True).close()
            uvicorn.run("chassis_app.api:app_from_env", factory=True, host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1")
        elif args.command == "serve-builder":
            import uvicorn
            uvicorn.run("chassis_app.builder:app_from_env", factory=True, host=args.host, port=args.port, proxy_headers=True, forwarded_allow_ips="127.0.0.1")
    except (auth.AuthError, ValueError, release.ReleaseError, RuntimeError) as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
