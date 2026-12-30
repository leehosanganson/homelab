{ inputs, lib, ... }:
let
  entrance = "factory-worker.homelab.leehosanganson.dev";
  cluster = "192.168.1.250";
  secrets = "/var/lib/factory-worker-secret";
in
{
  imports = [ (import ../worker.nix { inherit inputs; gatewayPort = 4000; proxyController = true; }) ];

  nixpkgs.config.allowUnfreePredicate = p: lib.getName p == "claude-code";
  services.factory-worker.instances.main = {
    environmentFiles = [ "${secrets}/agent.env" ];
    settings = {
      shared_secret_file = "${secrets}/shared";
      client_cert_file = "${secrets}/client.crt";
      client_key_file = "${secrets}/client.key";
      worker_id = "mac-mini";
      max_concurrent_jobs = 2;
    };
  };

  # The only way into the home network. Agents run as the same user as the Worker, so a plain opening to the
  # cluster would show them every application there. HAProxy passes on connections for Factory's Worker
  # entrance, and to three addresses of the AI gateway. It is the only user that may open them. HAProxy writes the
  # gateway's name and key into each request itself, so an agent can use the gateway but cannot read the key or reach
  # another application through it.
  networking.hosts."127.0.0.1" = [ entrance ];
  # The key arrives from the Mac (secrets.nix). Without it the gateway refuses Pi, and the Worker still connects.
  systemd.services.haproxy.serviceConfig.EnvironmentFile = "-${secrets}/gateway.env";
  # After configuration.nix has made the chain: put this above its REJECT line.
  networking.firewall.extraCommands = lib.mkAfter ''
    iptables -I mac-host -d ${cluster} -p tcp --dport 443 -m owner --uid-owner haproxy -j RETURN
  '';
}
