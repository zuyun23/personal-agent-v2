#!/bin/bash
# Lets the phone app reach this server through SSH, and nothing else of it.
#
#   sudo scripts/allow-phone.sh 'ecdsa-sha2-nistp256 AAAA... phone'
#   sudo scripts/allow-phone.sh --list
#   sudo scripts/allow-phone.sh --revoke        every phone, for when one was lost
#
# The first time it makes the system user "agentphone", which has no password and no shell. A
# phone's key may do one thing: be connected to the assistant's port on this machine. Each
# phone, and each app on one phone, has a key of its own; running this again adds one.
set -euo pipefail

NAME=agentphone
FOLDER=/var/lib/$NAME
KEYS=$FOLDER/.ssh/authorized_keys
CONF=/etc/ssh/sshd_config.d/50-$NAME.conf
PORT=${AGENT_PORT:-8100}

usage() { sed -n '4,6s/^# *//p' "$0" >&2; exit 1; }
[ $# = 1 ] || usage
[ "$(id -u)" = 0 ] || { echo "Run it with sudo." >&2; exit 1; }

case $1 in
--list)
  if [ -s "$KEYS" ]; then ssh-keygen -l -f "$KEYS"; else echo "No phone is allowed."; fi
  exit 0 ;;
--revoke)
  if id "$NAME" >/dev/null 2>&1; then
    [ ! -f "$KEYS" ] || : > "$KEYS"
    pkill -u "$NAME" || true
  fi
  echo "No phone is allowed any more, and open connections are closed."
  exit 0 ;;
-*) usage ;;
esac

# The key comes from a phone by way of a chat or a mail. It has to be one line, and a key.
KEY=$1
if ! [[ $KEY =~ ^ecdsa-sha2-nistp256\ [A-Za-z0-9+/]+=*(\ [A-Za-z0-9._-]+)?$ ]] ||
  ! ssh-keygen -l -f /dev/stdin <<<"$KEY" >/dev/null 2>&1; then
  echo "That is not a key as the app shows it: one line that begins with ecdsa-sha2-nistp256." >&2
  exit 1
fi

if ! id "$NAME" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$FOLDER" --create-home --shell /usr/sbin/nologin "$NAME"
fi
install -d -m 700 -o "$NAME" -g "$NAME" "$FOLDER" "$FOLDER/.ssh"
touch "$KEYS"
body=$(cut -d' ' -f2 <<<"$KEY")
# In the place of what was there for this key: the port may be another one now.
others=$(grep -vF "$body" "$KEYS" || true)
{
  [ -z "$others" ] || printf '%s\n' "$others"
  printf 'restrict,port-forwarding,permitopen="127.0.0.1:%s",command="/bin/false" %s\n' "$PORT" "$KEY"
} > "$KEYS.new"
chown "$NAME:$NAME" "$KEYS.new"
chmod 600 "$KEYS.new"
mv "$KEYS.new" "$KEYS"

# The same limits once more in the server's own settings, where no key line can widen them.
old=$(cat "$CONF" 2>/dev/null || true)
cat > "$CONF" <<CONF_END
Match User $NAME
    AuthenticationMethods publickey
    AllowTcpForwarding local
    PermitOpen 127.0.0.1:$PORT
    PermitListen none
    AllowAgentForwarding no
    AllowStreamLocalForwarding no
    X11Forwarding no
    PermitTTY no
    PermitTunnel no
    ForceCommand /bin/false
    ClientAliveInterval 600
    ClientAliveCountMax 2
CONF_END
chmod 644 "$CONF"
if ! sshd -t; then
  # Never leave a server that would not take connections after its next start.
  if [ -n "$old" ]; then printf '%s\n' "$old" > "$CONF"; else rm -f "$CONF"; fi
  echo "The SSH server does not accept these settings. They were taken back." >&2
  exit 1
fi
# Where it is only started by a connection there is nothing to reload.
if command -v systemctl >/dev/null; then
  systemctl reload ssh 2>/dev/null || systemctl reload sshd 2>/dev/null || true
fi

echo
echo "Done. The app shows one of these fingerprints when it connects. It has to be the same:"
for file in /etc/ssh/ssh_host_*_key.pub; do ssh-keygen -l -E sha256 -f "$file"; done
