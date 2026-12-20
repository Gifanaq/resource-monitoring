set -e
if ! test -f demo/.env; then
 (umask 077; for key in LAB_DB LAB_STORAGE LAB_READER LAB_ADMIN LAB_EXPORT; do printf '%s=%s\n' "$key" "$(openssl rand -hex 18)"; done > demo/.env)
fi
