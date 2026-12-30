{ pkgs, ... }:
# Keeps the machine on the newest main of this repository and of dotfiles, and on the newest Factory build that passed
# its checks: the commit written in the public `dev` image. It builds first, waits until no agent is working, then
# switches. A build that does not stay up is undone and skipped.
let
  update = pkgs.writeShellApplication {
    name = "factory-update";
    runtimeInputs = with pkgs; [ coreutils curl git jq nix systemd (callPackage ../quiet.nix { }) ];
    text = ''
      repo=leehosanganson/factory-worker
      unit=factory-worker-main.service
      profile=/nix/var/nix/profiles/system
      state=/var/lib/factory-update
      get() { curl -fsSL --retry 3 --max-time 60 "$@"; }
      head_of() { git ls-remote "https://github.com/leehosanganson/$1.git" refs/heads/main | cut -f1; }

      token=$(get "https://ghcr.io/token?scope=repository:$repo:pull" | jq -er .token)
      image() {
        get -H "Authorization: Bearer $token" -H "Accept: application/vnd.oci.image.index.v1+json" \
          -H "Accept: application/vnd.oci.image.manifest.v1+json" "https://ghcr.io/v2/$repo/$1"
      }
      manifest=$(image manifests/dev | jq -er '.manifests[] | select(.platform.architecture == "arm64") | .digest')
      config=$(image "manifests/$manifest" | jq -er .config.digest)
      build=$(image "blobs/$config" | jq -er '.config.Labels["org.opencontainers.image.revision"]')
      homelab=$(head_of homelab)
      dotfiles=$(head_of dotfiles)
      for commit in "$build" "$homelab" "$dotfiles"; do
        [[ $commit =~ ^[0-9a-f]{40}$ ]] || { echo "a source names no commit"; exit 1; }
      done

      new="factory:$build homelab:$homelab dotfiles:$dotfiles"
      [[ $new != "$(cat "$state/current" 2>/dev/null)" ]] || exit 0
      [[ $new != "$(cat "$state/skip" 2>/dev/null)" ]] || exit 0

      echo "building $new"
      system=$(nix build --extra-experimental-features 'nix-command flakes' --cores 2 --max-jobs 1 \
        --no-write-lock-file --out-link "$state/result" --print-out-paths \
        --override-input factory "github:leehosanganson/factory/$build" \
        --override-input dotfiles "github:leehosanganson/dotfiles/$dotfiles" \
        "github:leehosanganson/homelab/$homelab?dir=nixos/factory-worker#nixosConfigurations.factory-vm.config.system.build.toplevel")

      before=$(readlink -f "$profile")
      if [[ $system == "$before" ]]; then echo "$new" > "$state/current"; exit 0; fi
      factory-wait-quiet || { echo "an agent is working; trying again later"; exit 0; }

      switch() { nix-env -p "$profile" --set "$1" && "$1/bin/switch-to-configuration" switch; }
      healthy() {
        local pid
        systemctl is-active --quiet "$unit" || return 1
        pid=$(systemctl show -P MainPID "$unit")
        sleep 45
        systemctl is-active --quiet "$unit" && [[ $(systemctl show -P MainPID "$unit") == "$pid" ]]
      }
      if switch "$system" && healthy; then
        echo "$new" > "$state/current"
        echo "now on $new"
      else
        echo "$new" > "$state/skip"
        echo "$new did not stay up; going back"
        switch "$before"
        exit 1
      fi
    '';
  };
in
{
  systemd.services.factory-update = {
    description = "Update this machine and its Factory Worker";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    # Its own switch must not stop it halfway.
    restartIfChanged = false;
    stopIfChanged = false;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${update}/bin/factory-update";
      StateDirectory = "factory-update";
      StateDirectoryMode = "0700";
      TimeoutStartSec = "3h";
      Nice = 10;
    };
  };
  systemd.timers.factory-update = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "10min";
      OnUnitInactiveSec = "10min";
    };
  };
}
