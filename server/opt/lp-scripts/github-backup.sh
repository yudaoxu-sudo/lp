#!/bin/bash
# 服务器直接 push GitHub（deploy key），不依赖 Mac
set -u
REPO=/opt/lp-repo
export GIT_SSH_COMMAND="ssh -i /root/.ssh/lp_deploy -o BatchMode=yes -o StrictHostKeyChecking=accept-new"
LOG=/var/log/lp-github-backup.log
exec >>"$LOG" 2>&1
echo "=== $(date '+%F %T') ==="
cd "$REPO" || exit 1
git pull --rebase -q || git reset --hard origin/main -q

mkdir -p server/opt server/etc/systemd server/etc/cron.d server/etc/configs
for d in lp-monitor lp-scan lp-exec lp-scripts lp-okx-monitor lp-ledger lp-policy lp-analyze lp-watch lp-bot lp-api; do
  mkdir -p "server/opt/$d"
  rsync -a --delete --exclude node_modules --exclude '__pycache__' --exclude '*.pyc' --exclude '*.bak*' \
    "/opt/$d/" "server/opt/$d/"
done
rsync -a /etc/systemd/system/lp-*.service /etc/systemd/system/lp-*.timer server/etc/systemd/ 2>/dev/null
rsync -a /etc/cron.d/lp-* server/etc/cron.d/ 2>/dev/null
for f in /etc/lp-monitor/2846725.json /etc/lp-monitor/7702839.json /etc/lp-monitor/2864636.json /etc/lp-okx-monitor/config.json /etc/lp-okx-autoclaim/config.json /etc/lp-monitor/config.json; do
  name=$(echo "$f" | tr '/' '_')
  cat "$f" > "server/etc/configs/$name" 2>/dev/null || true
done
cat /etc/lp-scan/env > server/etc/configs/_etc_lp-scan_env 2>/dev/null || true

python3 - <<'PY'
import json, os, re
base='/opt/lp-repo/server/etc/configs'
for fn in os.listdir(base):
    p=os.path.join(base,fn)
    if fn.endswith('.json'):
        try:
            d=json.load(open(p))
            for k in ('telegram_bot_token','telegram_chat_id','webhook_url'):
                if k in d: d[k]='REDACTED'
            json.dump(d,open(p,'w'),indent=2)
        except Exception: pass
    else:
        s=open(p).read(); s=re.sub(r'=.*','=REDACTED',s); open(p,'w').write(s)
PY

git add -A
if git diff --cached --quiet; then
  echo "no changes"
else
  git -c user.name="lp-server" -c user.email="lp-server@local" commit -q -m "server backup $(date '+%F %T')"
  git push -q origin main && echo "pushed"
fi
