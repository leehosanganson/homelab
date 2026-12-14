{ config
, lib
, ...
}:
let
  cfg = config.homelab.tailscale;
  routing = cfg.subnetRoutes != [ ] || cfg.exitNode;
in
{
  options.homelab.tailscale = {
    subnetRoutes = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "LAN subnets to advertise to the tailnet.";
    };

    exitNode = lib.mkOption {
      type = lib.types.bool;
      default = false;
      description = "Advertise this host as a Tailscale exit node.";
    };
  };

  config = {
    # lockKernelModules blocks runtime autoload; load netfilter modules so tailscale's
    # iptables-nft can create the nat POSTROUTING chain and MARK forwarded traffic.
    # tailscaled installs these rules in client mode too, so load them on every host.
    # Mirrors nixos/modules/k3s.nix.
    boot.kernelModules = [
      "tun" # tailscaled's own modprobe races the lock at boot
      "nf_nat"
      "nft_chain_nat"
      "xt_MASQUERADE"
      "xt_mark"
      "xt_connmark" # tailscale restores packet marks on return traffic via CONNMARK
      "ip_tables"
    ];

    services.tailscale = {
      enable = true;
      openFirewall = true; # UDP for WireGuard NAT traversal
      # Server mode enables IP forwarding so the host can route tailnet clients
      # to the advertised LAN subnets or the internet (exit node).
      useRoutingFeatures = if routing then "server" else "client";
      # Advertise the LAN subnets so tailnet clients can reach internal
      # services (e.g. *.homelab.leehosanganson.dev → HAProxy VIP) over the
      # tailnet. Routes and exit nodes must also be approved in the Tailscale
      # admin console.
      extraSetFlags =
        lib.optional (cfg.subnetRoutes != [ ])
          "--advertise-routes=${builtins.concatStringsSep "," cfg.subnetRoutes}"
        ++ lib.optional cfg.exitNode "--advertise-exit-node";
    };
  };
}
