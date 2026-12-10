#!/usr/bin/env bash
# MCP JWT signing key lifecycle for one deployment environment.
#
# Usage:
#   server/scripts/mcp_jwt_key.sh generate [private-key-dir] [kid]
#   server/scripts/mcp_jwt_key.sh verify [private-key-dir] [kid]
#
# The public key is written to server/conf/mcp-jwt-keys/<kid>.pem.
# kid defaults to public_YYYYMMDD; MCP servers read the whole directory
# and select by JWT header kid (file name).
# The private key defaults to server/conf/private.pem and should use an external
# secure directory in production.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
SERVER_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
CONF_DIR="${SERVER_DIR}/conf"
PUBLIC_KEY_DIR="${CONF_DIR}/mcp-jwt-keys"
PRIVATE_KEY_DIR="${CONF_DIR}"
PRIVATE_KEY="${PRIVATE_KEY_DIR}/private.pem"
PUBLIC_KEY_KID=""
PUBLIC_KEY=""
TEMP_PATH=""

cleanup() {
    if [[ -n "${TEMP_PATH}" ]]; then
        rm -rf -- "${TEMP_PATH}"
    fi
}
trap cleanup EXIT

usage() {
    cat <<'EOF'
Usage:
  server/scripts/mcp_jwt_key.sh generate [private-key-dir] [kid]
  server/scripts/mcp_jwt_key.sh verify [private-key-dir] [kid]

Commands:
  generate         Create a key pair once. Refuses to overwrite.
  verify           Verify the key pair, public key format, and private permissions.

Default private key directory:
  server/conf

Public key path:
  server/conf/mcp-jwt-keys/<kid>.pem

  kid defaults to public_YYYYMMDD, e.g. public_20261210.pem. For rotation, put a new
  <kid>.pem in the directory and set MCP_IDENTITY_KEY_ID=<kid> on the issuer.
  verify without kid auto-detects the only *.pem in the directory.
EOF
}

set_paths() {
    PRIVATE_KEY_DIR="${1:-${CONF_DIR}}"
    PRIVATE_KEY="${PRIVATE_KEY_DIR}/private.pem"
    PUBLIC_KEY_KID="${2:-public_$(date +%Y%m%d)}"
    PUBLIC_KEY="${PUBLIC_KEY_DIR}/${PUBLIC_KEY_KID}.pem"
}

# verify 未显式给 kid 时，目录里只有一把公钥就自动用它，多把则要求指定
resolve_verify_public_key() {
    local kid="${1:-}"
    if [[ -n "${kid}" ]]; then
        PUBLIC_KEY_KID="${kid}"
        PUBLIC_KEY="${PUBLIC_KEY_DIR}/${PUBLIC_KEY_KID}.pem"
        return
    fi
    local keys=("${PUBLIC_KEY_DIR}"/*.pem)
    if [[ ! -e "${keys[0]}" ]]; then
        printf 'No public key found in %s\n' "${PUBLIC_KEY_DIR}" >&2
        exit 1
    fi
    if (( ${#keys[@]} > 1 )); then
        printf 'Multiple public keys found in %s; specify kid\n' "${PUBLIC_KEY_DIR}" >&2
        exit 1
    fi
    PUBLIC_KEY="${keys[0]}"
    PUBLIC_KEY_KID="$(basename "${PUBLIC_KEY}" .pem)"
}

require_openssl() {
    if ! command -v openssl >/dev/null 2>&1; then
        printf 'openssl is required\n' >&2
        exit 1
    fi
}

file_mode() {
    if stat -c '%a' "$1" >/dev/null 2>&1; then
        stat -c '%a' "$1"
    elif stat -f '%Lp' "$1" >/dev/null 2>&1; then
        stat -f '%Lp' "$1"
    else
        printf 'Unable to read file permissions: %s\n' "$1" >&2
        exit 1
    fi
}

verify_pair() {
    if [[ ! -f "${PRIVATE_KEY}" ]]; then
        printf 'Missing private key: %s\n' "${PRIVATE_KEY}" >&2
        exit 1
    fi
    if [[ ! -f "${PUBLIC_KEY}" ]]; then
        printf 'Missing public key: %s\n' "${PUBLIC_KEY}" >&2
        exit 1
    fi

    local mode
    mode="$(file_mode "${PRIVATE_KEY}")"
    if [[ ! "${mode}" =~ ^[0-7]{3,4}$ ]]; then
        printf 'Unexpected private key permissions: %s (%s)\n' "${PRIVATE_KEY}" "${mode}" >&2
        exit 1
    fi
    if (( (8#${mode} & 8#077) != 0 )); then
        printf 'Private key permissions are too broad: %s (%s), expected 600\n' "${PRIVATE_KEY}" "${mode}" >&2
        exit 1
    fi

    TEMP_PATH="$(mktemp)"
    if ! openssl pkey -in "${PRIVATE_KEY}" -pubout -out "${TEMP_PATH}" >/dev/null 2>&1; then
        printf 'Unable to read private key: %s\n' "${PRIVATE_KEY}" >&2
        exit 1
    fi
    if ! openssl pkey -pubin -in "${PUBLIC_KEY}" -noout >/dev/null 2>&1; then
        printf 'Invalid public key: %s\n' "${PUBLIC_KEY}" >&2
        exit 1
    fi
    if ! cmp -s "${TEMP_PATH}" "${PUBLIC_KEY}"; then
        printf 'Private and public keys do not match\n' >&2
        exit 1
    fi
    rm -f -- "${TEMP_PATH}"
    TEMP_PATH=""

    printf 'Key pair OK\n'
    printf 'Private key: %s\n' "${PRIVATE_KEY}"
    printf 'Public key: %s\n' "${PUBLIC_KEY}"
    local fingerprint
    fingerprint="$(
        openssl pkey -pubin -in "${PUBLIC_KEY}" -outform DER 2>/dev/null \
            | openssl dgst -sha256 -r \
            | awk '{print $1}'
    )"
    printf 'Public key SHA256: %s\n' "${fingerprint}"
}

generate_keys() {
    require_openssl
    if [[ -e "${PRIVATE_KEY}" || -e "${PUBLIC_KEY}" || -L "${PRIVATE_KEY}" || -L "${PUBLIC_KEY}" ]]; then
        printf 'Refusing to overwrite existing key files:\n' >&2
        printf '  private: %s\n' "${PRIVATE_KEY}" >&2
        printf '  public:  %s\n' "${PUBLIC_KEY}" >&2
        exit 1
    fi

    umask 077
    mkdir -p "${PRIVATE_KEY_DIR}"
    mkdir -p "${PUBLIC_KEY_DIR}"
    TEMP_PATH="$(mktemp -d "${CONF_DIR}/.mcp-jwt-keygen.XXXXXX")"
    local private_tmp="${TEMP_PATH}/private.pem"
    local public_tmp="${TEMP_PATH}/public.pem"

    openssl genpkey \
        -algorithm RSA \
        -pkeyopt rsa_keygen_bits:2048 \
        -out "${private_tmp}" >/dev/null 2>&1
    chmod 600 "${private_tmp}"
    openssl pkey -in "${private_tmp}" -pubout -out "${public_tmp}" >/dev/null 2>&1
    chmod 644 "${public_tmp}"

    if ! cmp -s <(openssl pkey -in "${private_tmp}" -pubout 2>/dev/null) "${public_tmp}"; then
        printf 'Generated private and public keys do not match\n' >&2
        exit 1
    fi

    mv "${public_tmp}" "${PUBLIC_KEY}"
    if ! mv "${private_tmp}" "${PRIVATE_KEY}"; then
        rm -f -- "${PUBLIC_KEY}"
        printf 'Failed to install private key; removed the new public key\n' >&2
        exit 1
    fi
    rm -rf -- "${TEMP_PATH}"
    TEMP_PATH=""
    verify_pair
    printf 'Issuer env: MCP_IDENTITY_KEY_ID=%s\n' "${PUBLIC_KEY_KID}"
}

case "${1:-}" in
    generate)
        if (( $# > 3 )); then
            usage >&2
            exit 2
        fi
        set_paths "${2:-}" "${3:-}"
        generate_keys
        ;;
    verify)
        if (( $# > 3 )); then
            usage >&2
            exit 2
        fi
        PRIVATE_KEY_DIR="${2:-${CONF_DIR}}"
        PRIVATE_KEY="${PRIVATE_KEY_DIR}/private.pem"
        require_openssl
        resolve_verify_public_key "${3:-}"
        verify_pair
        ;;
    help|-h|--help)
        usage
        ;;
    *)
        usage >&2
        exit 2
        ;;
esac
