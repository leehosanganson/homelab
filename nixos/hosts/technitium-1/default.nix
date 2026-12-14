{ sops-secrets, ... }: {
  imports = [
    ../../modules/users.nix
    ../../modules/hardening.nix
    ../../modules/technitium.nix
    ../../modules/tailscale.nix
    ../../modules/auto-upgrade.nix
    ../../modules/disko.nix
    ../../modules/sops-bootstrap.nix
  ];

  system.stateVersion = "26.05";

  networking = {
    hostName = "technitium-1";
    useDHCP = false;
    usePredictableInterfaceNames = false;
    interfaces.eth0.ipv4.addresses = [
      {
        address = "192.168.1.211";
        prefixLength = 24;
      }
    ];
    defaultGateway = "192.168.1.1";
    nameservers = [ "1.1.1.1" "9.9.9.9" ];
  };

  sops.defaultSopsFile = "${sops-secrets}/secrets.yaml";

  homelab.technitium = {
    clusterPeerIPs = [ "192.168.1.212" ];
    clusterDomain = "technitium-cluster.infra.leehosanganson.dev";
    reconciliation.enable = true;
  };

  # Advertise the LAN subnet to the tailnet so remote clients can reach
  # internal services (resolved by Technitium → HAProxy VIP 192.168.1.250).
  homelab.tailscale.subnetRoutes = [ "192.168.1.0/24" ];
  # Let tailnet clients route their internet traffic through the homelab.
  homelab.tailscale.exitNode = true;
}
