{ lib, pkgs, ... }:
{
  networking.hostName = "factory-vm";

  # uid and home match lima.yaml, so Lima's first-boot user and this one are the same account.
  users.users.ansonlee = {
    isNormalUser = true;
    uid = 1000;
    extraGroups = [ "wheel" ];
  };

  # lima-init rewrites the user's authorized_keys at every boot, so our keys live in their own file.
  # mode makes it a real file: sshd refuses keys below the group-writable /nix/store.
  environment.etc."ssh/owner_keys" = {
    text = ''
      ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAICZCH1vjRkNiw4b8btoOqd9WdPrN3lRc1lCrF3fWzfb+ lhs-mbp
      ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFOuRvc3yYsvjGSLlvtiSTGYx8YscOGAxuLoQEgP/llb lhs-desktop
      ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIFLmxFZ+MJIFIMc/t3bY/EzbN6io/c2lZw1Ab9R68NJk mac-mini
    '';
    mode = "0444";
  };
  services.openssh = {
    authorizedKeysFiles = [ "/etc/ssh/owner_keys" ];
    settings = {
      PasswordAuthentication = false;
      KbdInteractiveAuthentication = false;
      PermitRootLogin = "no";
      AllowUsers = [ "ansonlee" ];
      # Lima's forward keeps a connection half open after its client has gone. Without this, 64 of them close the door.
      ClientAliveInterval = 30;
      ClientAliveCountMax = 3;
    };
  };

  # Lima runs in plain mode: no mounts, no port forwards, no guest agent.
  # The agent is what normally starts lima-init, and Lima waits for lima-init's "boot done" file.
  systemd.services.lima-guestagent.enable = lib.mkForce false;
  systemd.services.lima-init.wantedBy = [ "multi-user.target" ];

  environment.systemPackages = [ pkgs.bubblewrap ];

  # Lima's gateway leads to the Mac's own localhost (file sharing, screen sharing, SSH).
  # Allow only its DNS. Agents run here, so the home network and the Tailscale devices (100.64.0.0/10) are closed too:
  # only the public internet is open. An address in the home network that the Worker needs goes above the REJECT line.
  networking.firewall = {
    extraCommands = ''
      iptables -N mac-host 2>/dev/null || iptables -F mac-host
      iptables -A mac-host -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
      iptables -A mac-host -d 192.168.5.2 -p udp -m multiport --dports 53,67 -j RETURN
      iptables -A mac-host -d 192.168.5.2 -p tcp --dport 53 -j RETURN
      iptables -A mac-host -o lo -j RETURN
      iptables -A mac-host -d 10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,169.254.0.0/16 -j REJECT
      iptables -C OUTPUT -j mac-host 2>/dev/null || iptables -I OUTPUT -j mac-host
    '';
    extraStopCommands = ''
      iptables -D OUTPUT -j mac-host 2>/dev/null || true
    '';
  };

  # /boot is 249 MB and a kernel with its initrd takes about 100 MB, so only two fit.
  boot.loader.grub.configurationLimit = 1;
  nix.gc = {
    automatic = true;
    dates = "weekly";
    options = "--delete-older-than 14d";
  };
  nix.settings = {
    min-free = 5 * 1024 * 1024 * 1024;
    max-free = 10 * 1024 * 1024 * 1024;
  };
}
