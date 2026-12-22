#!/bin/sh
# NetworkManager runs this (as root) when a connection comes up or goes down. On the Pi's own Wi-Fi
# hotspot (src/piscu_lan/hotspot.py), whose password is no secret, only the web interface can be reached:
# no radio, no SSH, and nothing on other networks.
#
# Arguments: the interface and what happens. Installed in dispatcher.d and in dispatcher.d/pre-up.d.
CONFIG=${PISCU_CONFIG:-/etc/piscu-lan/piscu-lan.toml} # another file only for tests
TABLE=piscu_lan_hotspot

setting() { # a number in [web]
    sed -n '/^\[web\]/,/^\[[^w]/s/^'"$1"' *= *\([0-9][0-9]*\).*/\1/p' "$CONFIG" 2>/dev/null | head -n 1
}

remove() {
    nft delete table inet $TABLE 2>/dev/null || true
}

if [ "${CONNECTION_ID:-}" != PiSCU-LAN-hotspot ]; then
    # Another network on the same Wi-Fi: the rules must never stay behind there.
    case "$2" in
        pre-up | up) ! nft list table inet $TABLE 2>/dev/null | grep -qF "\"$1\"" || remove ;;
    esac
    exit 0
fi

case "$2" in
    pre-up)
        case "$1" in *[!A-Za-z0-9_.-]* | "") exit 1 ;; esac
        port=$(setting port)
        https=$(setting https_port)
        [ "${https:-0}" != 0 ] || https=
        remove
        # DHCP, DNS, the name piscu-lan.local, ping and the web interface.
        nft -f - <<RULES || logger -t piscu-lan "the Wi-Fi hotspot has no firewall"
table inet $TABLE {
    chain input {
        type filter hook input priority -10; policy accept;
        iifname != "$1" accept
        ct state established,related accept
        udp dport { 53, 67, 5353 } accept
        tcp dport { 53, ${port:-80}${https:+, $https} } accept
        icmp type echo-request accept
        drop
    }
    chain forward {
        type filter hook forward priority -10; policy accept;
        iifname "$1" drop
        oifname "$1" drop
    }
}
RULES
        ;;
    down) remove ;;
esac
