#!/bin/sh
set -eu

EGRESS_MODE="${EGRESS_MODE:-shadowsocks}"
case "$EGRESS_MODE" in
    shadowsocks)
        EGRESS_SERVER_IP="${EGRESS_SERVER_IP:?EGRESS_SERVER_IP must be an IPv4 literal}"
        EGRESS_SERVER_PORT="${EGRESS_SERVER_PORT:-28443}"
        ;;
    direct)
        DNS_UPSTREAM_IP="${DNS_UPSTREAM_IP:?DNS_UPSTREAM_IP must be an IPv4 literal}"
        DNS_UPSTREAM_PORT="${DNS_UPSTREAM_PORT:-53}"
        ;;
    *)
        echo 'EGRESS_MODE must be direct or shadowsocks' >&2
        exit 1
        ;;
esac

# Deny all IPv4 and IPv6 egress by default
iptables -P OUTPUT DROP
ip6tables -P OUTPUT DROP
iptables -F OUTPUT
ip6tables -F OUTPUT

if [ "$EGRESS_MODE" = direct ]; then
    # The configured resolver is the only DNS server sing-box may reach
    iptables -A OUTPUT \
      -d "$DNS_UPSTREAM_IP/32" \
      -p tcp --dport "$DNS_UPSTREAM_PORT" \
      -j ACCEPT
fi

# Block direct DNS egress, including Docker's built-in DNS
iptables -A OUTPUT -p udp --dport 53 -j REJECT
iptables -A OUTPUT -p tcp --dport 53 -j REJECT
iptables -A OUTPUT -d 127.0.0.11/32 -j REJECT

# Allow loopback: browser to sing-box
iptables -A OUTPUT -o lo -j ACCEPT

# Allow replies on established connections
iptables -A OUTPUT -m conntrack \
  --ctstate ESTABLISHED,RELATED -j ACCEPT

if [ "$EGRESS_MODE" = shadowsocks ]; then
    # The only allowed new outbound connection
    iptables -A OUTPUT \
      -d "$EGRESS_SERVER_IP/32" \
      -p tcp --dport "$EGRESS_SERVER_PORT" \
      -j ACCEPT
else
    # Keep the host, its LAN, Tailscale and other private ranges unreachable
    # Keep this list identical to check.sh
    for network in 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 169.254.0.0/16 \
        172.16.0.0/12 192.0.0.0/24 192.168.0.0/16 198.18.0.0/15 224.0.0.0/4 240.0.0.0/4; do
        iptables -A OUTPUT -d "$network" -j REJECT
    done
    # New TCP connections to public IPv4 only; UDP (including QUIC) stays blocked
    iptables -A OUTPUT -p tcp -j ACCEPT
fi

sh /check.sh

echo "Egress firewall initialized ($EGRESS_MODE)"
iptables -S OUTPUT

exec sleep infinity
