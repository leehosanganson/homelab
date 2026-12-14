{ config
, lib
, pkgs
, ...
}:
let
  cfg = config.homelab.k3s;
  isServer = cfg.role == "server";
  nodeIPs = import ./k3s-node-ips.nix;
  peerIPs = lib.filter (ip: ip != nodeIPs.${config.networking.hostName}) (lib.attrValues nodeIPs);

  # Leader leases for the control-plane controllers: a failed-over leader takes
  # up to 60s to replace, in exchange for surviving etcd stalls up to 40s.
  leaseFlags = [
    "leader-elect-lease-duration=60s"
    "leader-elect-renew-deadline=40s"
    "leader-elect-retry-period=5s"
  ];

  # kube-router can ACCEPT local probes before CILIUM_OUTPUT marks their identity.
  # Match Cilium's exclusions; mark only traffic routed through its host device.
  ciliumHostMarkRule = "OUTPUT -o cilium_host -m mark ! --mark 0xd00/0xf00 -m mark ! --mark 0xe00/0xf00 -m mark ! --mark 0x400/0xf00 -m mark ! --mark 0xa00/0xe00 -m mark ! --mark 0x800/0xe00 -m comment --comment 'homelab: preserve Cilium host identity before kube-router' -j MARK --set-xmark 0xc00/0xf00";

  # Wrapper for the Synology CSI node plugin's `chroot /host env iscsiadm ...`
  # invocations. synology-csi v1.2.1's parseSessions() does an unguarded
  # `strings.Split(e[3], ":")[1]` on each line of `iscsiadm -m session` output,
  # which panics with "index out of range [1] with length 1" whenever a line's
  # 4th whitespace field (the IQN position) contains no colon. On NixOS with
  # open-iscsi 2.1.12 a session can be caught mid-teardown (no IQN yet), so the
  # node plugin crash-loops, which also leaves the node without a stable volume
  # dataset (NodeStageVolume then fails with "Volume[..] is not found"). Filtering
  # `-m session` output to well-formed lines (4th field has a colon => an IQN)
  # prevents the panic while preserving every legitimate session line.
  iscsiadmWrapper = pkgs.writeShellScriptBin "iscsiadm" ''
    real="${config.services.openiscsi.package}/bin/iscsiadm"
    gawk="${pkgs.gawk}/bin/awk"
    if [ "''${1:-}" = "-m" ] && [ "''${2:-}" = "session" ]; then
      # CombinedOutput() merges stderr; normalise like the driver does and drop
      # any line the parser would choke on, while preserving the real exit code.
      "$real" "$@" 2>&1 | "$gawk" 'NF < 4 || $4 ~ /:/'
      exit "''${PIPESTATUS[0]}"
    fi
    exec "$real" "$@"
  '';
in
{
  options.homelab.k3s = {
    enable = lib.mkEnableOption "k3s node";

    role = lib.mkOption {
      type = lib.types.enum [ "server" "agent" ];
      description = "k3s node role: control-plane 'server' or worker (agent).";
    };

    serverAddr = lib.mkOption {
      type = lib.types.str;
      description = "URL of an existing k3s server to join (e.g. https://192.168.1.250:6443).";
    };

    extraFlags = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      description = "Extra flags passed to the k3s binary.";
    };
  };

  # Each block below owns one feature: its kernel modules, services, files and
  # firewall rules stay together. NixOS merges the blocks' lists automatically.
  config = lib.mkIf cfg.enable (lib.mkMerge [
    # Core: k3s itself, kubelet resource reservations, and node memory safety.
    {
      sops.secrets."k3s-token" = {
        mode = "0400";
      };

      # Let the kernel load modules on demand. The hardening module locks
      # module loading after boot, so every module k3s, Cilium, kube-router or
      # a CSI driver might need had to be listed here in advance, and each
      # missing one caused an outage that only a rebuild plus reboot could fix.
      # On demand loading follows k3s/Cilium/CSI upgrades without changes here.
      security.lockKernelModules = lib.mkForce false;

      # Rarely used protocols with a history of kernel bugs: stop on demand
      # loading for them. Nothing in this cluster uses them.
      boot.blacklistedKernelModules = [
        "dccp"
        "sctp"
        "rds"
        "tipc"
        "n_hdlc"
        "ax25"
        "netrom"
        "rose"
        "x25"
        "appletalk"
        "atm"
        "can"
        "af_802154"
        "psnap"
        "p8022"
      ];

      # Preload only modules that must exist before their first use, because
      # no syscall triggers on demand loading for them. k3s's own modprobe
      # calls fail on NixOS (modprobe is not on the k3s unit PATH).
      boot.kernelModules = [
        "overlay" # containerd overlayfs snapshotter; k3s checks for it at start
        "br_netfilter" # creates net.bridge.bridge-nf-call-* sysctls kube-proxy and CNI need
        "nf_conntrack" # creates net.netfilter.nf_conntrack_* sysctls kube-proxy sets at start
        "tun" # /dev/net/tun for userspace VPN pods (e.g. Gluetun)
      ];

      zramSwap.enable = false;

      services.earlyoom = {
        enable = true;
        freeMemThreshold = 5;
        extraArgs = [ "--avoid" "^(k3s|systemd|sshd|containerd)$" ];
      };

      # k3s needs the cluster token for joins (server<->server and agent<->server).
      services.k3s = {
        enable = true;
        inherit (cfg) role serverAddr;
        extraFlags = cfg.extraFlags ++ [
          "--kubelet-arg=system-reserved=cpu=500m,memory=768Mi"
          # On servers the k3s process also hosts etcd and the API server: its
          # RSS measured 1.1Gi after boot and 2.2Gi after 3 days. Reserving only
          # 512Mi let pods fill the rest of a 4Gi controller until it thrashed.
          "--kubelet-arg=kube-reserved=cpu=250m,memory=${if isServer then "2Gi" else "512Mi"}"
          "--kubelet-arg=eviction-soft=memory.available<600Mi"
          "--kubelet-arg=eviction-soft-grace-period=memory.available=30s"
        ] ++ [
          "--kubelet-arg=eviction-hard=memory.available<400Mi,nodefs.available<10%,imagefs.available<15%,nodefs.inodesFree<5%,imagefs.inodesFree<5%"
        ] ++ lib.optionals isServer ([
          "--kube-apiserver-arg=enable-aggregator-routing=true"
          # The servers' etcd disks are shared consumer NVMe drives whose syncs
          # stall for seconds when other VMs write heavily. With the defaults
          # (100ms heartbeat, 1s election) each stall changed the etcd leader.
          "--etcd-arg=heartbeat-interval=500"
          "--etcd-arg=election-timeout=5000"
        ] ++ lib.concatMap (component: map (flag: "--${component}-arg=${flag}") leaseFlags) [
          # A lease renewal that misses its deadline makes the whole k3s process
          # exit, restarting this server's API server and etcd member too. With
          # the defaults (10s deadline) this happened about once a day.
          "kube-controller-manager"
          "kube-cloud-controller-manager"
          "kube-scheduler"
        ]);
        disable = lib.optionals isServer [
          # Will be managed by FluxCD
          "metrics-server"
          "traefik"
        ];
        tokenFile = config.sops.secrets."k3s-token".path;
      };

      # k3s's own controllers (deploy, helm) hold a separate lease, set only
      # through these variables. Defaults are 45s/30s/2s.
      systemd.services.k3s.environment = lib.mkIf isServer {
        CATTLE_ELECTION_LEASE_DURATION = "90s";
        CATTLE_ELECTION_RENEW_DEADLINE = "60s";
        CATTLE_ELECTION_RETRY_PERIOD = "5s";
      };
    }

    # Node Feature Discovery: NFD bind-mounts /lib, but NixOS's modules/<kernel>
    # entry is an absolute symlink into /nix/store. That target is not mounted
    # in the NFD container, so copy only modules.builtin into a small runtime
    # tree before K3s starts and point /lib at it.
    {
      systemd.services.nfd-kernel-modules = {
        description = "Expose the running kernel builtin-module list to NFD";
        wantedBy = [ "k3s.service" ];
        after = [ "systemd-tmpfiles-setup.service" ];
        before = [ "k3s.service" ];
        serviceConfig.Type = "oneshot";
        script = ''
          kernel="$(uname -r)"
          source="/run/booted-system/kernel-modules/lib/modules/$kernel/modules.builtin"
          target="/run/nfd-kernel-modules/modules/$kernel/modules.builtin"
          ${pkgs.coreutils}/bin/install -D -m 0444 "$source" "$target"
        '';
      };

      systemd.tmpfiles.rules = [
        "L+ /lib - - - - /run/nfd-kernel-modules"
      ];
    }

    # Storage: in-tree NFS PVs and the Synology CSI (iSCSI) node plugin. Both
    # run their mount helpers on the host, which expects FHS paths NixOS lacks.
    {
      # kubelet mounts in-tree NFS PVs (spec.nfs, e.g. media-pv / qbit-download)
      # by running `mount -t nfs`, and util-linux finds the type-specific helper
      # (mount.nfs) on the k3s unit's PATH. Upstream sets that PATH to only the
      # (usually unset) zfs package. The systemd `path` option appends /bin and
      # /sbin to each entry, so "/" and "/usr" add /bin:/sbin and
      # /usr/bin:/usr/sbin, where the tmpfiles rules below place mount.nfs.
      # Changing this PATH restarts k3s on the next switch.
      systemd.services.k3s.path = [
        "/"
        "/usr"
      ];

      # NFSv4 client support: declaring nfs/nfs4 as supported filesystems adds
      # nfs-utils to system.fsPackages and starts rpcbind/idmapd/statd. Without
      # them kubelet's mount fails with "fsconfig() failed: NFS: mount program
      # didn't pass remote address." (exit 32). (services.nfs.client no longer
      # exists in this nixpkgs.)
      boot.supportedFilesystems = [ "nfs" "nfs4" ];

      # Synology CSI attaches need a host-side iscsid + config. The nixpkgs
      # openiscsi module also adds "iscsi_tcp" to boot.kernelModules.
      services.openiscsi = {
        enable = true;
        name = "iqn.2026-08.com.homelab.k3s:${config.networking.hostName}";
      };

      # The synology-csi node plugin runs `chroot /host env iscsiadm ...`; env
      # resolves via a FHS PATH (/usr/sbin, /sbin), which doesn't exist on
      # NixOS. Expose the wrapped iscsiadm and mount.nfs there.
      systemd.tmpfiles.rules = [
        "L+ /usr/sbin/iscsiadm - - - - ${iscsiadmWrapper}/bin/iscsiadm"
        "L+ /sbin/iscsiadm - - - - ${iscsiadmWrapper}/bin/iscsiadm"
        "L+ /sbin/mount.nfs - - - - ${pkgs.nfs-utils}/bin/mount.nfs"
        "L+ /sbin/mount.nfs4 - - - - ${pkgs.nfs-utils}/bin/mount.nfs"
        "L+ /usr/sbin/mount.nfs - - - - ${pkgs.nfs-utils}/bin/mount.nfs"
        "L+ /usr/sbin/mount.nfs4 - - - - ${pkgs.nfs-utils}/bin/mount.nfs"
      ];

      # Resolve the NAS hostname from /etc/hosts so host-level processes (e.g. the
      # synology-csi node plugin, which reads resolv.conf directly and bypasses the
      # nscd/nsncd cache) don't flood the local DNS resolver. Keep this in sync
      # with the home.lab zone in modules/technitium.nix if the NAS IP ever changes.
      networking.hosts = {
        "192.168.1.197" = [ "nas1.home.lab" ];
      };
    }

    # Cluster networking: ports k3s, Flannel and Cilium use between nodes.
    {
      networking.firewall = {
        enable = true;
        allowedTCPPorts =
          [ 22 ] # ssh (see hardening module)
          ++ [ 6443 ] # Kubernetes API server (server only; harmless on agents)
          ++ (lib.optionals isServer [ 2379 2380 ]) # etcd client/peer (server)
          ++ [ 10250 ] # kubelet port required by the metrics server (all nodes must be reachable)
          ++ [ 9100 ]; # node-exporter: Prometheus host scrape (hostNetwork)
        allowedUDPPorts = [
          8472 # Flannel VXLAN overlay (the existing cluster's CNI backend; k3s default)
        ];
        # Keep Geneve limited to cluster nodes instead of opening UDP 6081 to the LAN.
        extraCommands = ''
          iptables -w -t mangle -C ${ciliumHostMarkRule} 2>/dev/null ||
          iptables -w -t mangle -A ${ciliumHostMarkRule}
        '' + lib.concatMapStringsSep "\n"
          (peer: ''
            iptables -w -A nixos-fw -p udp --dport 6081 -s ${peer} -j nixos-fw-accept
            iptables -w -A nixos-fw -p tcp --dport 4240 -s ${peer} -j nixos-fw-accept
            iptables -w -A nixos-fw -p tcp -m multiport --dports 9962,9963 -s ${peer} -j nixos-fw-accept
          '')
          peerIPs;
        extraStopCommands = ''
          iptables -w -t mangle -D ${ciliumHostMarkRule} 2>/dev/null || true
        '';
      };
    }
  ]);
}
