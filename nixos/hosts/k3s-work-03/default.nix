{ pkgs, sops-secrets, ... }:
let
  # kube-router accepts local probes before Cilium's filter OUTPUT rule can
  # mark them as host traffic. Set the same mark earlier, for this node only.
  probeRule = "-o cilium_host -d 10.44.3.0/24 -p tcp -m multiport --dports 9090,9440 -m owner --uid-owner 0 -m mark --mark 0/0xf00 -m comment --comment flux-kubelet-probes -j MARK --set-xmark 0xc00/0xf00";
  output = "${pkgs.iptables}/bin/iptables -w -t mangle";
in
{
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
    hostName = "k3s-work-03";
    useDHCP = false;
    usePredictableInterfaceNames = false;
    interfaces.eth0.ipv4.addresses = [
      {
        address = "192.168.1.158";
        prefixLength = 24;
      }
    ];
    defaultGateway = "192.168.1.1";
    nameservers = [ "192.168.1.133" "1.1.1.1" "9.9.9.9" ];
  };

  # secrets — sops-nix decrypts at boot using the shared bootstrap-vm SSH key.
  sops.defaultSopsFile = "${sops-secrets}/secrets.yaml";

  systemd.services.cilium-flux-probe-mark = {
    description = "Preserve the Cilium host identity on local Flux health probes";
    wantedBy = [ "multi-user.target" ];
    serviceConfig = {
      Type = "oneshot";
      RemainAfterExit = true;
    };
    script = ''
      if ! ${output} -C OUTPUT ${probeRule}; then
        ${output} -A OUTPUT ${probeRule}
      fi
    '';
    preStop = ''
      if ${output} -C OUTPUT ${probeRule}; then
        ${output} -D OUTPUT ${probeRule}
      fi
    '';
  };

  homelab.k3s = {
    enable = true;
    role = "agent";
    serverAddr = "https://192.168.1.250:6443";
  };
}
