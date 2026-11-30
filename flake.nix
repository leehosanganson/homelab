{
  description = "Homelab developer shell";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
    nixpkgs-azure-cli.url = "github:nixos/nixpkgs/nixos-25.11";
    flake-utils.url = "github:numtide/flake-utils";
  };

  outputs = { nixpkgs, nixpkgs-azure-cli, flake-utils, ... }:
    flake-utils.lib.eachSystem [ "x86_64-linux" "aarch64-linux" "aarch64-darwin" "x86_64-darwin" ] (system:
      let
        pkgs = nixpkgs.legacyPackages.${system};
        azurePkgs = nixpkgs-azure-cli.legacyPackages.${system};
      in
      {
        devShells.default = pkgs.mkShell {
          packages = with pkgs; [
            opentofu
            kubectl
            k9s
            kubernetes-helm
            kustomize
            fluxcd
            sops
            age
            git
            jq
            yq-go
            kubectl-neat
            graphviz
            azurePkgs.azure-cli
          ];

          shellHook = ''
            echo ""
            echo "🏠 Homelab Dev Shell"
            echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            echo "Available tools:"
            echo "  tofu            — Infrastructure (Proxmox)"
            echo "  kubectl / k9s   — Kubernetes cluster interaction"
            echo "  helm            — Helm chart management"
            echo "  kustomize       — Kustomize overlay builds"
            echo "  flux            — FluxCD GitOps CLI"
            echo "  sops / age      — Secret management"
            echo "  jq / yq         — JSON/YAML processing"
            echo "  kubectl-neat    — Clean kubectl output"
            echo "  dot             — Graphviz diagram rendering"
            echo "  az              — Azure CLI"
            echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
            echo ""
          '';
        };
      });
}
