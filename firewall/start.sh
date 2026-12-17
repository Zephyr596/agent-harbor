#!/bin/sh
set -eu

EGRESS_SERVER_IP="${EGRESS_SERVER_IP:?EGRESS_SERVER_IP must be an IPv4 literal}"
EGRESS_SERVER_PORT="${EGRESS_SERVER_PORT:-28443}"

# Deny all IPv4 egress by default
iptables -P OUTPUT DROP
ip6tables -P OUTPUT DROP
iptables -F OUTPUT
ip6tables -F OUTPUT

# Block direct DNS egress, including Docker's built-in DNS
iptables -A OUTPUT -p udp --dport 53 -j REJECT
iptables -A OUTPUT -p tcp --dport 53 -j REJECT
iptables -A OUTPUT -d 127.0.0.11/32 -j REJECT

# Allow loopback: browser to sing-box
iptables -A OUTPUT -o lo -j ACCEPT

# Allow replies on established connections
iptables -A OUTPUT -m conntrack \
  --ctstate ESTABLISHED,RELATED -j ACCEPT

# The only allowed new outbound connection
iptables -A OUTPUT \
  -d "$EGRESS_SERVER_IP/32" \
  -p tcp --dport "$EGRESS_SERVER_PORT" \
  -j ACCEPT

sh /check.sh

echo "Egress firewall initialized"
iptables -S OUTPUT

exec sleep infinity
