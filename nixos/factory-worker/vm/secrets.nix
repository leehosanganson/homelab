{ pkgs, ... }:
# The Mac decrypts the secrets and sends each one here (hosts/mac-mini/factory-worker.nix in nix-config). The age key stays on the
# Mac, because agents work on this machine.
let
  quiet = pkgs.callPackage ../quiet.nix { };
  receive = { name, variable, file, owner, unit }: pkgs.writeShellApplication {
    name = "factory-receive-${name}";
    runtimeInputs = [ pkgs.coreutils pkgs.diffutils pkgs.systemd quiet ];
    text = ''
      file=/var/lib/factory-worker-secret/${file}
      umask 077
      new=$(mktemp "$file.XXXXXX")
      trap 'rm -f "$new"' EXIT
      IFS= read -r secret || [[ -n $secret ]]
      [[ $secret =~ ^[A-Za-z0-9_-]{20,}$ ]] || { echo "this is not a key; nothing was changed" >&2; exit 1; }
      printf '${variable}=%s\n' "$secret" > "$new"
      if cmp -s "$new" "$file"; then exit 0; fi
      chown ${owner} "$new"
      chmod 400 "$new"
      factory-wait-quiet || { echo "an agent is working; trying again later" >&2; exit 1; }
      mv "$new" "$file"
      systemctl restart ${unit}
      echo "${name} is new"
    '';
  };
in
{
  environment.systemPackages = [
    (receive {
      name = "claude-token";
      variable = "CLAUDE_CODE_OAUTH_TOKEN";
      file = "agent.env";
      owner = "factory-worker";
      unit = "factory-worker-main.service";
    })
    # Only HAProxy gets the key of the AI gateway, never the Worker or an agent (worker.nix).
    (receive {
      name = "gateway-key";
      variable = "LITELLM_API_KEY";
      file = "gateway.env";
      owner = "root";
      unit = "haproxy.service";
    })
  ];
}
