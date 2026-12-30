# What every Factory Worker shares: agents, their tools and instructions, the sandbox, and the way to the AI gateway.
{ inputs, gatewayPort, proxyController ? false, privateAgentConfig ? false }:
{ lib, pkgs, ... }:
let
  entrance = "factory-worker.homelab.leehosanganson.dev";
  cluster = "192.168.1.250";
  state = "/var/lib/factory-worker/main";
  gateway = "litellm.homelab.leehosanganson.dev";

  ai = "${inputs.dotfiles}/ai/.config/ai";
  # Pi's list of AI servers comes from dotfiles, but it asks HAProxy below, which adds the real key.
  noKey = "HAProxy adds the key";
  # Agents made in Factory name no model, and the sandbox hides Pi's settings, so Pi takes the first of the list.
  piDefault = "chatgpt/gpt-6.3-astra";
  piList = lib.importJSON "${inputs.dotfiles}/pi/.pi/agent/models.json";
  piOrder = lib.partition (m: m.id == piDefault) piList.providers.litellm.models;
  piModels = pkgs.writeText "pi-models.json" (builtins.toJSON (lib.recursiveUpdate piList {
    providers.litellm = {
      baseUrl = "http://127.0.0.1:${toString gatewayPort}/v1";
      apiKey = noKey;
      models = assert piOrder.right != [ ]; piOrder.right ++ piOrder.wrong;
    };
  }));
  # Codex opens a websocket first, which the gateway has not, so it gets a server entry of its own.
  codex = pkgs.writeShellScriptBin "codex" ''
    exec ${lib.getExe pkgs.codex} -c model=${piDefault} -c model_provider=litellm \
      -c 'model_providers.litellm={name="LiteLLM",base_url="http://127.0.0.1:${toString gatewayPort}/v1",env_key="CODEX_API_KEY",wire_api="responses",supports_websockets=false}' "$@"
  '';
  # Pi reads no folder for the whole machine, and the sandbox hides its own. Text-only runs ask for no skills: leave them.
  pi = pkgs.writeShellScriptBin "pi" ''
    for arg in "$@"; do
      case "$arg" in --no-skills|--list-models|--version) exec ${lib.getExe' pkgs.pi-coding-agent "pi"} "$@" ;; esac
    done
    exec ${lib.getExe' pkgs.pi-coding-agent "pi"} --append-system-prompt ${ai}/AGENTS.md --skill ${ai}/skills "$@"
  '';
  piLogin = pkgs.writeText "pi-auth.json" (builtins.toJSON { litellm = { type = "api_key"; key = noKey; }; });
  # An agent gets no environment variables of the Worker, so node tells Playwright where the browser is.
  node = pkgs.symlinkJoin {
    name = "nodejs-with-browser";
    paths = [ pkgs.nodejs_24 ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      wrapProgram $out/bin/node --set-default PLAYWRIGHT_CHROMIUM_EXECUTABLE ${lib.getExe pkgs.chromium}
    '';
  };

  agentFiles = {
    "claude-code/CLAUDE.md".source = "${ai}/AGENTS.md";
    "claude-code/.claude/skills".source = "${ai}/skills";
    "claude-code/.claude/agents".source = "${ai}/agents";
    "codex/skills".source = "${ai}/skills";
    "codex/config.toml".source = (pkgs.formats.toml { }).generate "codex-config.toml" (lib.importTOML "${inputs.dotfiles}/codex/.codex/config.toml" // {
      developer_instructions = builtins.readFile "${ai}/AGENTS.md";
    });
  };
  privateEtc = pkgs.linkFarm "factory-agent-config" (lib.mapAttrsToList (name: file: {
    inherit name;
    path = file.source;
  }) agentFiles);
in
{
  imports = [ inputs.factory.nixosModules.factory-worker ];

  # On a shared machine only the Worker should see these system-wide agent settings.
  environment.etc = lib.mkIf (!privateAgentConfig) agentFiles;
  systemd.services.factory-worker-main.serviceConfig.BindReadOnlyPaths = lib.mkIf privateAgentConfig [
    "${privateEtc}/claude-code:/etc/claude-code"
    "${privateEtc}/codex:/etc/codex"
  ];

  # What agents need to build and test Factory.
  services.factory-worker.instances.main.extraPackages = [
    node
    pkgs.chromium
    pkgs.curl
    pkgs.diffutils
    pkgs.gawk
    pkgs.gcc
    pkgs.gnumake
    pkgs.gnutar
    # Factory needs the newest Go fixes, and the stable package set gets them first.
    inputs.nixpkgs.legacyPackages.${pkgs.stdenv.hostPlatform.system}.go_1_26
    pkgs.gzip
    pkgs.jq
    pkgs.perl
    pkgs.postgresql_18
    pkgs.procps
    pkgs.python3
    pkgs.ripgrep
  ];
  fonts.packages = [ pkgs.inter pkgs.dejavu_fonts ];

  services.factory-worker = {
    enable = true;
    instances.main = {
      environment.PI_CODING_AGENT_DIR = "${state}/pi";
      environment.CODEX_API_KEY = "haproxy-adds-the-key";
      settings = {
        controller_base_url = "https://${entrance}";
        require_harness_credentials = true;
        repositories.local = "${state}/checkouts/local";
        projects_folder = "${state}/projects";
        harness_profiles.claude = {
          adapter = "claude";
          executable = lib.getExe pkgs.claude-code;
          repositories = [ "local" ];
        };
        harness_profiles.pi = {
          adapter = "pi";
          executable = lib.getExe pi;
          repositories = [ "local" ];
        };
        harness_profiles.codex = {
          adapter = "codex";
          executable = lib.getExe codex;
          repositories = [ "local" ];
        };
        host_sandbox.enabled = true;
        limits = {
          job_timeout = "2h";
          harness_output_bytes = 1048576;
        };
      };
    };
  };

  # Factory wants real files that only the Worker can read, not links.
  systemd.services.factory-worker-main.preStart = ''
    ${pkgs.coreutils}/bin/install -d -m 700 ${state}/pi
    ${pkgs.coreutils}/bin/install -m 600 ${piModels} ${state}/pi/models.json
    ${pkgs.coreutils}/bin/install -m 600 ${piLogin} ${state}/pi/auth.json
  '';

  services.haproxy = {
    enable = true;
    config = ''
      defaults
        mode tcp
        timeout connect 5s
        timeout client 2m
        timeout server 2m
    '' + lib.optionalString proxyController ''
      frontend worker
        bind 127.0.0.1:443
        tcp-request inspect-delay 5s
        tcp-request content accept if { req.ssl_sni -i ${entrance} }
        tcp-request content reject
        default_backend cluster
      backend cluster
        server cluster ${cluster}:443
    '' + ''

      frontend models
        mode http
        bind 127.0.0.1:${toString gatewayPort}
        timeout client 30m
        http-request deny unless { path /v1/chat/completions /v1/responses /v1/models }
        http-request del-header x-litellm-api-key
        http-request del-header api-key
        http-request del-header x-api-key
        http-request set-header Host ${gateway}
        http-request set-header Authorization "Bearer %[env(LITELLM_API_KEY)]"
        default_backend gateway
      backend gateway
        mode http
        timeout server 30m
        server gateway ${cluster}:443 ssl verify required ca-file /etc/ssl/certs/ca-bundle.crt sni str(${gateway}) verifyhost ${gateway}
    '';
  };
}
