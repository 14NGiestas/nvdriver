{
  description = "REA environment: Ghidra headless for the closed NVIDIA RM object";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/b7c2ada94fe99c15b0dbcf4d11fd7850b957a436";

  outputs = { self, nixpkgs }:
    let
      system = "x86_64-linux";
      pkgs = import nixpkgs { inherit system; };
    in {
      packages.${system}.default = pkgs.ghidra-bin;
      devShells.${system}.default = pkgs.mkShell {
        packages = [ pkgs.ghidra-bin pkgs.jdk17 ];
      };
    };
}
