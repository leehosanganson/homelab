{ lib, sops-secrets, ... }:
let
  k3sNodeIPs = lib.attrValues (import ../../modules/k3s-node-ips.nix);
  trustedSources = lib.map (ip: "${ip}/32") k3sNodeIPs;
  hermesPorts = [ 8644 9119 ];
  hermesFirewallRules = lib.concatStringsSep "\n" (
    lib.concatMap
      (source: lib.map
        (port: "iptables -w -A nixos-fw -i eth0 -s ${source} -p tcp --dport ${lib.toString port} -j nixos-fw-accept")
        hermesPorts)
      trustedSources);
in
{
  imports = [
    ../../modules/users.nix
    ../../modules/hermes-agent.nix
    ../../modules/auto-upgrade.nix
    ../../modules/disko.nix
    ../../modules/sops-bootstrap.nix
  ];

  system.stateVersion = "26.05";

  # Let the interactive admin account share HERMES_HOME with the gateway
  # service so `hermes` over SSH works without switching users.
  users.users.ansonlee.extraGroups = [ "hermes" ];

  # The cron/skill system writes executable scripts under ~/.hermes/scripts.
  # Ensure it is created with the right ownership so the gateway service can
  # write cron scripts and the interactive user can inspect them.
  systemd.tmpfiles.rules = [
    "d /var/lib/hermes/.hermes/scripts 2770 hermes hermes - -"
  ];

  networking = {
    hostName = "hermes-agent";
    useDHCP = false;
    usePredictableInterfaceNames = false;
    interfaces.eth0.ipv4.addresses = [
      {
        address = "192.168.1.27";
        prefixLength = 24;
      }
    ];
    defaultGateway = "192.168.1.1";
    nameservers = [ "192.168.1.211" "192.168.1.212" ];
  };

  services.qemuGuest.enable = true;

  sops = {
    defaultSopsFile = "${sops-secrets}/secrets.yaml";

    secrets = {
      "hermes-env" = {
        owner = "hermes";
        group = "hermes";
        # Let sops-nix use the default /run/secrets path; the Hermes NixOS
        # module activation script merges environmentFiles into .env, so the
        # secret file must not already be .env.
      };
      "kube-config" = {
        owner = "hermes";
        group = "hermes";
        mode = "0400";
        path = "/var/lib/hermes/.kube/config";
      };
    };
  };

  services.openssh = {
    enable = true;
    settings.PasswordAuthentication = false;
    settings.PermitRootLogin = "prohibit-password";
  };

  services.resolved = {
    enable = true;
    settings.Resolve.DNSSEC = "false";
  };

  networking.firewall.enable = true;
  networking.firewall.allowedTCPPorts = [ 22 ];
  # Pod egress arrives with its node IP after source NAT; allow only cluster nodes to Hermes ports.
  networking.firewall.extraCommands = hermesFirewallRules;
}
