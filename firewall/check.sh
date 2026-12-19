#!/bin/sh
set -eu

case "${1:-}" in
    '')
        ipv4=$(iptables -S OUTPUT)
        ipv6=$(ip6tables -S OUTPUT)
        ;;
    --snapshot)
        ipv4=${IPV4_RULES:?}
        ipv6=${IPV6_RULES:?}
        ;;
    *) exit 2 ;;
esac

require_line() {
    IFS= read -r actual || exit 1
    for expected do
        if [ "$actual" = "$expected" ]; then return 0; fi
    done
    exit 1
}

reject() {
    require_line "$1 -j REJECT" "$1 -j REJECT --reject-with icmp-port-unreachable"
}

mode=${EGRESS_MODE:-shadowsocks}
case "$mode" in shadowsocks|direct) ;; *) exit 1 ;; esac

[ "$ipv6" = '-P OUTPUT DROP' ] || exit 1
{
    require_line '-P OUTPUT DROP'
    if [ "$mode" = direct ]; then
        require_line "-A OUTPUT -d ${DNS_UPSTREAM_IP:?}/32 -p tcp -m tcp --dport ${DNS_UPSTREAM_PORT:-53} -j ACCEPT"
    fi
    reject '-A OUTPUT -p udp -m udp --dport 53'
    reject '-A OUTPUT -p tcp -m tcp --dport 53'
    reject '-A OUTPUT -d 127.0.0.11/32'
    require_line '-A OUTPUT -o lo -j ACCEPT'
    require_line '-A OUTPUT -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT' \
        '-A OUTPUT -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT'
    if [ "$mode" = shadowsocks ]; then
        require_line "-A OUTPUT -d ${EGRESS_SERVER_IP:?}/32 -p tcp -m tcp --dport ${EGRESS_SERVER_PORT:-28443} -j ACCEPT"
    else
        # Keep this list identical to start.sh
        for network in 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 \
            172.16.0.0/12 192.0.0.0/24 192.168.0.0/16 198.18.0.0/15 224.0.0.0/4 240.0.0.0/4; do
            reject "-A OUTPUT -d $network"
        done
        require_line '-A OUTPUT -p tcp -j ACCEPT'
    fi
    if IFS= read -r extra; then exit 1; fi
} <<EOF
$ipv4
EOF
