{ sops-secrets, ... }: {
  imports = [
    ../../modules/users.nix
    ../../modules/hardening.nix
    ../../modules/k3s.nix
    ../../modules/auto-upgrade.nix
    ../../modules/disko.nix
    ../../modules/sops-bootstrap.nix
  ];

  system.stateVersion = "26.05";

  networking = {
    hostName = "k3s-ctrl-01";
    useDHCP = false;
    usePredictableInterfaceNames = false;
    interfaces.eth0.ipv4.addresses = [
      {
        address = "192.168.1.151";
        prefixLength = 24;
      }
    ];
    defaultGateway = "192.168.1.1";
    # Host OS resolver: Technitium, then a public fallback.
    nameservers = [ "192.168.1.211" "192.168.1.212" "1.1.1.1" ];
  };

  # secrets — sops-nix decrypts at boot using the shared bootstrap-vm SSH key.
  sops.defaultSopsFile = "${sops-secrets}/secrets.yaml";

  homelab.k3s = {
    enable = true;
    role = "server";
    serverAddr = "https://192.168.1.250:6443";
    extraFlags = [
      "--tls-san"
      "192.168.1.250"
      "--node-taint=node-role.kubernetes.io/control-plane=true:NoSchedule"
    ];
  };
}
