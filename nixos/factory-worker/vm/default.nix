{ inputs, ... }:
{
  imports = [
    "${inputs.nixos-lima}/lima.nix"
    ./machine.nix
    ./worker.nix
    ./secrets.nix
    ./update.nix
  ];
}
