#!/bin/sh
# Creates the three server users and the folder permissions that keep them apart.
# Run once as root:  sh setup-users.sh /srv/chassis
#
#   chassis        runs prod and the builder chat. Owns prod's data, the backups and the builder's files.
#   chassis-dev    runs the dev copy. Dev runs code nobody has reviewed yet, so it cannot open prod's data.
#   chassis-agent  the coding agent. It can write the dev code folder and nothing else of Chassis.
set -eu
ROOT="${1:?usage: setup-users.sh <root folder, e.g. /srv/chassis>}"

getent group chassis-code >/dev/null || groupadd --system chassis-code
for user in chassis chassis-dev chassis-agent; do
    id "$user" >/dev/null 2>&1 || useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin "$user"
done
usermod -a -G chassis-code,chassis-dev chassis      # may write dev's code (Keep, Discard) and refresh dev's data
usermod -a -G chassis-code chassis-agent            # may write dev's code

mkdir -p "$ROOT/prod/data" "$ROOT/prod/releases" "$ROOT/prod/backups" "$ROOT/builder" "$ROOT/dev/code" "$ROOT/dev/data" "$ROOT/bin"
chown root:root "$ROOT" "$ROOT/bin" && chmod 755 "$ROOT" "$ROOT/bin"

# Prod and the builder's own files: the chassis user only.
chown -R chassis:chassis "$ROOT/prod" "$ROOT/builder"
chmod 700 "$ROOT/prod" "$ROOT/builder"

# Dev: the code is writable by the agent and by chassis; dev itself only reads it.
chown chassis:chassis "$ROOT/dev" && chmod 755 "$ROOT/dev"
chown -R chassis-agent:chassis-code "$ROOT/dev/code"
find "$ROOT/dev/code" -type d -exec chmod 2775 {} +
find "$ROOT/dev/code" -type f -exec chmod g+rw,o+r {} +
[ -e "$ROOT/dev/current" ] || ln -s code "$ROOT/dev/current"

# Dev's own data: the dev user, plus chassis so it can put a fresh, login-free copy of the cards there.
chown chassis-dev:chassis-dev "$ROOT/dev/data" && chmod 2770 "$ROOT/dev/data"
# The agent's own home, for its settings and caches. Nothing else lives there.
mkdir -p /var/lib/chassis-agent && chown chassis-agent:chassis-agent /var/lib/chassis-agent && chmod 700 /var/lib/chassis-agent
echo "Users and folders are set under $ROOT."
