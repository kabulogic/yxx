#!/usr/bin/env bash

set -Eeuo pipefail

readonly DEFAULT_PORT="22"
readonly DEFAULT_KEY_FILE="${HOME}/.ssh/id_ed25519"

fail() {
    printf '错误：%s\n' "$1" >&2
    exit 1
}

command -v ssh >/dev/null 2>&1 || fail '未找到 ssh，请先安装 OpenSSH 客户端。'
command -v ssh-keygen >/dev/null 2>&1 || fail '未找到 ssh-keygen，请先安装 OpenSSH 客户端。'

printf '目标设备信息（SSH 密码只会由 ssh 命令安全地提示输入，不会保存到脚本中）\n\n'
read -r -p '目标 IP 或主机名：' target_host
[[ -n "$target_host" ]] || fail '目标 IP 或主机名不能为空。'

read -r -p '目标用户名：' target_user
[[ -n "$target_user" ]] || fail '目标用户名不能为空。'

read -r -p "SSH 端口 [${DEFAULT_PORT}]：" target_port
target_port="${target_port:-$DEFAULT_PORT}"
[[ "$target_port" =~ ^[0-9]+$ ]] || fail 'SSH 端口必须是数字。'

read -r -p "本机密钥文件 [${DEFAULT_KEY_FILE}]：" key_file
key_file="${key_file:-$DEFAULT_KEY_FILE}"
pub_key_file="${key_file}.pub"

mkdir -p "$(dirname "$key_file")"
chmod 700 "$(dirname "$key_file")"

if [[ ! -f "$key_file" || ! -f "$pub_key_file" ]]; then
    printf '\n正在生成 SSH 密钥：%s\n' "$key_file"
    ssh-keygen -t ed25519 -f "$key_file" -N '' -C "${target_user}@${target_host}"
else
    printf '\n复用已有 SSH 密钥：%s\n' "$key_file"
fi

chmod 600 "$key_file"
chmod 644 "$pub_key_file"

remote="${target_user}@${target_host}"
printf '\n即将连接 %s:%s，请按提示输入一次目标设备密码。\n' "$target_host" "$target_port"

if command -v ssh-copy-id >/dev/null 2>&1; then
    ssh-copy-id \
        -p "$target_port" \
        -i "$pub_key_file" \
        -o PreferredAuthentications=password \
        -o PubkeyAuthentication=no \
        "$remote"
else
    printf '本机未找到 ssh-copy-id，使用备用方式复制公钥。\n'
    ssh \
        -p "$target_port" \
        -o PreferredAuthentications=password \
        -o PubkeyAuthentication=no \
        "$remote" \
        'umask 077; mkdir -p "$HOME/.ssh"; cat >> "$HOME/.ssh/authorized_keys"' \
        < "$pub_key_file"
fi

printf '\n正在测试免密登录……\n'
ssh \
    -p "$target_port" \
    -i "$key_file" \
    -o BatchMode=yes \
    -o IdentitiesOnly=yes \
    "$remote" 'printf "免密登录成功：%s@%s\\n" "$USER" "$(hostname)"'

printf '\n配置完成。以后可以这样登录：\n'
printf '  ssh -p %q -i %q %q\n' "$target_port" "$key_file" "$remote"
