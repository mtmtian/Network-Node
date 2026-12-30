#!/usr/bin/env bash
# Shared deployment pipeline. Provider adapters implement this interface:
# provider_init, provider_preflight, provider_configure, provider_provision,
# provider_install, provider_print_summary. Existing-host adapters may also
# implement read-only provider_readiness before profile state is created.

build_server_env() {
  local target="$1" k d
  export_var() { printf 'export %s=%q\n' "$1" "$2"; }
  {
    for k in REALITY_PORT REALITY_TARGET REALITY_SNI DEVICES HY2_PORT_RANGE HY2_HOP_INTERVAL HY2_SNI HY2_OBFS_ENABLE HY2_MASQUERADE_URL HY2_ACME_ENABLE HY2_ACME_DOMAIN HY2_ACME_EMAIL HY2_ACME_DNS_PROVIDER XRAY_VERSION HYSTERIA_VERSION ANYTLS_VERSION; do
      export_var "$k" "$(varval "$k")"
    done
    for k in REALITY_SHORTID HY2_PORT ANYTLS_PORT ANYTLS_PASS; do
      export_var "$k" "$(secret_get "$k")"
    done
    for d in $DEVICES; do
      export_var "REALITY_UUID_$d" "$(secret_get "REALITY_UUID_$d")"
      export_var "HY2_PASS_$d" "$(secret_get "HY2_PASS_$d")"
    done
    if [ "${HY2_OBFS_ENABLE:-false}" = "true" ]; then
      export_var HY2_OBFS_PASSWORD "$(secret_get HY2_OBFS_PASSWORD)"
    fi
    if [ "${HY2_ACME_ENABLE:-false}" = "true" ]; then
      export_var HY2_ACME_DNS_TOKEN "$(secret_get HY2_ACME_DNS_TOKEN)"
    fi
  } > "$target"
  chmod 600 "$target"
}

cleanup_deploy_tmp() {
  [ -z "${DEPLOY_TMP_DIR:-}" ] || rm -rf "$DEPLOY_TMP_DIR"
}

redact_server_output() {
  sed -E 's/^(REALITY_PUBLIC_KEY=|HY2_CERT_SHA256=).*/\1[redacted]/'
}

run_deploy() {
  printf '\n\033[1;35m=== %s ===\033[0m\n\n' "$PROVIDER_TITLE"

  provider_init "$@"
  provider_preflight
  if declare -F provider_readiness >/dev/null 2>&1; then
    provider_readiness
  fi
  provider_configure
  load_conf
  python3 "$PROJECT_DIR/core/settings.py" validate "$STATE_DIR"
  REALITY_TARGET="${REALITY_TARGET:-${REALITY_SNI}:443}"
  export REALITY_TARGET
  ok "$PROVIDER_DESCRIPTION  设备=[$DEVICES]"

  PROFILE_NAME="$PROFILE_NAME" \
    NETWORK_NODE_STATE_DIR="$STATE_DIR" \
    bash "$PROJECT_DIR/core/secrets.sh"
  load_secrets

  # Validate generated ports/state as well, before any external mutation.
  python3 "$PROJECT_DIR/core/settings.py" validate "$STATE_DIR"

  provider_provision
  load_secrets

  local srv_env srv_out rc pub
  DEPLOY_TMP_DIR="$(mktemp -d)"
  trap cleanup_deploy_tmp EXIT
  srv_env="$DEPLOY_TMP_DIR/server-env.sh"
  build_server_env "$srv_env"

  say "上传并执行服务端安装脚本（首次通常 2-5 分钟）"
  set +e
  srv_out="$(provider_install "$PROJECT_DIR/core/setup-server.sh" "$PROJECT_DIR/core/download.sh" "$srv_env" 2>&1)"
  rc=$?
  set -e
  echo "$srv_out" | redact_server_output | sed 's/^/    │ /'
  [ "$rc" -eq 0 ] || die "远端安装失败（见上方日志）"

  pub="$(echo "$srv_out" | grep '^REALITY_PUBLIC_KEY=' | tail -1 | cut -d= -f2)"
  [ -n "$pub" ] || die "未能取回 Reality 公钥"
  setkv REALITY_PUBLIC "$pub"
  local cert_fingerprint
  cert_fingerprint="$(printf '%s\n' "$srv_out" | sed -n 's/^HY2_CERT_SHA256=//p' | tail -1)"
  if [ -n "$cert_fingerprint" ]; then
    setkv HY2_CERT_SHA256 "$cert_fingerprint"
  fi

  say "生成共享身份客户端配置（Stash + Mihomo）"
    NETWORK_NODE_ROOT="$PROJECT_DIR" \
    NETWORK_NODE_STATE_DIR="$STATE_DIR" \
    NETWORK_NODE_CLIENTS_DIR="$CLIENTS_DIR" \
    NETWORK_NODE_PROFILE="$PROFILE_NAME" \
    python3 "$PROJECT_DIR/core/gen-clash.py"

  printf '\n\033[1;32m=== 部署完成 ===\033[0m\n'
  provider_print_summary
  echo "  Reality   : TCP $REALITY_PORT"
  echo "  Hysteria2 : UDP $HY2_PORT"
  echo "  AnyTLS    : TCP $ANYTLS_PORT"
  echo "  Stash 配置: $CLIENTS_DIR/stash/${CLIENT_FILE_PREFIX:-$PROFILE_NAME}.yaml"
  echo "  Mihomo 配置: $CLIENTS_DIR/mihomo/${CLIENT_FILE_PREFIX:-$PROFILE_NAME}.yaml"
  echo "  凭据位置  : ${SECRETS_FILE}（工具自动管理，无需记忆；不要复制到聊天）"
}
