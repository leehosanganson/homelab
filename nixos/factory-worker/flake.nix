{
  description = "Factory Workers: the shared setup, and the Linux machine on the Mac mini";

  # A flake of its own, so a computer that imports it does not also load the private inputs of ../flake.nix.
  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-26.11";
    nixos-lima = {
      url = "github:nixos-lima/nixos-lima/v0.2.2";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    factory = {
      url = "github:leehosanganson/factory";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    dotfiles = {
      url = "github:leehosanganson/dotfiles";
      flake = false;
    };
  };

  outputs = { nixpkgs, ... }@inputs: {
    # A module for a computer: worker { gatewayPort = 14000; }
    lib.worker = args: import ./worker.nix (args // { inherit inputs; });
    nixosModules.self-update = import ./self-update.nix { inherit inputs; };

    nixosConfigurations.factory-vm = nixpkgs.lib.nixosSystem {
      system = "aarch64-linux";
      specialArgs = { inherit inputs; };
      modules = [ ./vm ];
    };
  };
}
