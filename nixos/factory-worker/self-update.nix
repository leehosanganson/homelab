{ inputs }:
{ lib, pkgs, ... }:
# Keeps only the Factory program of the Worker on the newest build that passed its checks: the commit written in the
# public `dev` image. The computer itself changes only when its owner rebuilds. It waits until no agent is working; a
# build that does not stay up is undone and skipped.
let
  profile = "/nix/var/nix/profiles/factory-worker";
  bundled = inputs.factory.packages.${pkgs.stdenv.hostPlatform.system}.factory;
  update = pkgs.writeShellApplication {
    name = "factory-worker-update";
    runtimeInputs = with pkgs; [ coreutils curl git jq nix systemd (callPackage ./quiet.nix { }) ];
    text = ''
      repo=leehosanganson/factory-worker
      unit=factory-worker-main.service
      profile=${profile}
      state=/var/lib/factory-worker-update
      get() { curl -fsSL --retry 3 --max-time 60 "$@"; }

      token=$(get "https://ghcr.io/token?scope=repository:$repo:pull" | jq -er .token)
      image() {
        get -H "Authorization: Bearer $token" -H "Accept: application/vnd.oci.image.index.v1+json" \
          -H "Accept: application/vnd.oci.image.manifest.v1+json" "https://ghcr.io/v2/$repo/$1"
      }
      manifest=$(image manifests/dev | jq -er '.manifests[] | select(.platform.architecture == "amd64") | .digest')
      config=$(image "manifests/$manifest" | jq -er .config.digest)
      build=$(image "blobs/$config" | jq -er '.config.Labels["org.opencontainers.image.revision"]')
      [[ $build =~ ^[0-9a-f]{40}$ ]] || { echo "the image names no commit"; exit 1; }
      [[ $build != "$(cat "$state/current" 2>/dev/null)" ]] || exit 0
      [[ $build != "$(cat "$state/skip" 2>/dev/null)" ]] || exit 0

      new=$(nix build --extra-experimental-features 'nix-command flakes' --cores 2 --max-jobs 1 \
        --out-link "$state/result" --print-out-paths "github:leehosanganson/factory/$build#factory")
      before=$(readlink -f "$profile" || true)
      if [[ $new == "$before" ]]; then echo "$build" > "$state/current"; exit 0; fi
      factory-wait-quiet || { echo "an agent is working; trying again later"; exit 0; }

      healthy() {
        local pid
        systemctl is-active --quiet "$unit" || return 1
        pid=$(systemctl show -P MainPID "$unit")
        sleep 45
        systemctl is-active --quiet "$unit" && [[ $(systemctl show -P MainPID "$unit") == "$pid" ]]
      }
      nix-env -p "$profile" --set "$new"
      if systemctl restart "$unit" && healthy; then
        echo "$build" > "$state/current"
        nix-env -p "$profile" --delete-generations +2
        echo "now on $build"
      else
        echo "$build" > "$state/skip"
        echo "$build did not stay up; going back"
        if [[ -x $before/bin/factory ]]; then nix-env -p "$profile" --set "$before"; else rm -f "$profile"; fi
        systemctl restart "$unit"
        exit 1
      fi
    '';
  };
in
{
  services.factory-worker.package = pkgs.writeShellScriptBin "factory" ''
    [ -x ${profile}/bin/factory ] && exec ${profile}/bin/factory "$@"
    exec ${lib.getExe bundled} "$@"
  '';
  systemd.services.factory-worker-update = {
    description = "Update the Factory Worker's program";
    after = [ "network-online.target" ];
    wants = [ "network-online.target" ];
    restartIfChanged = false;
    stopIfChanged = false;
    serviceConfig = {
      Type = "oneshot";
      ExecStart = "${update}/bin/factory-worker-update";
      StateDirectory = "factory-worker-update";
      StateDirectoryMode = "0700";
      TimeoutStartSec = "3h";
      Nice = 15;
      CPUWeight = 20;
      IOWeight = 20;
    };
  };
  systemd.timers.factory-worker-update = {
    wantedBy = [ "timers.target" ];
    timerConfig = {
      OnBootSec = "15min";
      OnUnitInactiveSec = "15min";
    };
  };
}
