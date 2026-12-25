# SPDX-License-Identifier: GPL-3.0-or-later
{
  description = "KLayout Penguin と、そのビルドと実行に要る TR-1um の環境（macOS と Linux）";

  inputs = {
    # KLayout、Qt、Xschem。nixpkgs も nix-eda が選んだ版のままにすると、ビルド済みの物を使える。
    nix-eda.url = "github:fossi-foundation/nix-eda/7.20.0";
    # nix develop は、対話用の bash を nixpkgs という名前の入力から探す。
    nixpkgs.follows = "nix-eda/nixpkgs";
    tr1um = {
      url = "github:OpenSUSI/TR-1um/dev";
      flake = false;
    };
  };

  outputs =
    {
      self,
      nix-eda,
      tr1um,
      ...
    }:
    let
      lib = nix-eda.inputs.nixpkgs.lib;
      systems = [
        "aarch64-darwin"
        "x86_64-linux"
        # 次の 2 つは、試験していない。
        "x86_64-darwin"
        "aarch64-linux"
      ];

      # penguin/nix/archive が作った書庫には VERSION があり、C++ のソースはない。
      version =
        if builtins.pathExists ../../VERSION then
          lib.fileContents ../../VERSION
        else
          "${lib.substring 0 8 self.lastModifiedDate}-${self.shortRev or self.dirtyShortRev or "local"}";
      buildable =
        system: builtins.pathExists ../../src || builtins.pathExists (../../native + "/${system}");

      environment =
        system:
        let
          pkgs = nix-eda.legacyPackages.${system};
          mac = pkgs.stdenv.isDarwin;
          pdkRoot = pkgs.linkFarm "pdk-root" [
            {
              name = "TR-1um";
              path = tr1um;
            }
          ];

          # 使える X11 の画面の番号を出力する。なければ XQuartz を起動する。
          x11 = pkgs.writeShellApplication {
            name = "penguin-x11";
            runtimeInputs = [
              pkgs.xquartz
              pkgs.quartz-wm
              pkgs.xset
            ];
            text = ''
              answers() { DISPLAY=$1 xset q >/dev/null 2>&1; }
              if [[ -n ''${DISPLAY:-} ]] && answers "$DISPLAY"; then
                echo "$DISPLAY"
                exit
              fi
              number=1
              while [[ -e /tmp/.X11-unix/X$number || -e /tmp/.X$number-lock ]]; do
                if answers ":$number"; then
                  echo ":$number"
                  exit
                fi
                number=$((number + 1))
              done
              log=''${XDG_CACHE_HOME:-$HOME/.cache}/klayout-penguin
              mkdir -p "$log"
              nohup Xquartz ":$number" -nolisten tcp >"$log/xquartz.log" 2>&1 &
              for _ in {1..100}; do
                if answers ":$number"; then
                  DISPLAY=":$number" nohup quartz-wm >"$log/quartz-wm.log" 2>&1 &
                  echo ":$number"
                  exit
                fi
                sleep 0.1
              done
              echo "XQuartz did not start, see $log/xquartz.log" >&2
              exit 1
            '';
          };

          # 作業フォルダに xschemrc がなければ、PDK の物を読む。画面を使わない -x では XQuartz を起動しない。
          # tests/xschem_x11.py はこのラッパーの閉包から Xvfb などを探すので、最後の行で参照しておく。
          xschem = pkgs.writeShellScriptBin "xschem" ''
            args=()
            case " $* " in
              *" --rcfile"*) ;;
              *) [ -f ./xschemrc ] || args=(--rcfile "$PDK_ROOT/$PDK/libs.tech/xschem/xschemrc") ;;
            esac
            ${pkgs.lib.optionalString mac ''
              case " $* " in
                *" -x "* | *" --no_x "*) ;;
                *) DISPLAY=$(${x11}/bin/penguin-x11) || exit 1; export DISPLAY ;;
              esac
            ''}
            exec ${pkgs.xschem}/bin/xschem "''${args[@]}" "$@"
            # ${if mac then pkgs.xquartz else pkgs.xorg-server} ${pkgs.xauth} ${pkgs.xset}
          '';

          # macOS では、KLayout の中の Python が KLayout を Python の本体と取り違える。
          # Python の子プロセスを起動するたびに KLayout が開かないよう、本物の場所を教える。
          klayout =
            if mac then
              pkgs.writeShellScriptBin "klayout" ''
                export PYTHONEXECUTABLE=${pkgs.python3}/bin/python3
                exec ${pkgs.klayout-gdsfactory}/bin/klayout "$@"
              ''
            else
              pkgs.klayout-gdsfactory;

          fonts = pkgs.writeText "fonts.conf" ''
            <?xml version="1.0"?>
            <!DOCTYPE fontconfig SYSTEM "fonts.dtd">
            <fontconfig>
              <dir>${pkgs.inter}</dir>
              <dir>${pkgs.ipaexfont}</dir>
              <cachedir prefix="xdg">fontconfig</cachedir>
              <alias>
                <family>Sans Serif</family>
                <prefer><family>Inter</family><family>IPAexGothic</family></prefer>
              </alias>
            </fontconfig>
          '';
        in
        {
          packages = {
            inherit (pkgs) ccache;
          }
          # penguin/env はこのフォルダだけを Nix に渡すので、そこにはソースがない。
          // lib.optionalAttrs (buildable system) {
            klayout-penguin = pkgs.callPackage ./package.nix {
              inherit xschem pdkRoot version;
              source = self.sourceInfo.outPath;
            };
          };
          devShells.tr1um = pkgs.mkShell (
            {
              name = "eda-TR-1um";
              packages = [
                klayout
                xschem
                # Xschem から回路を動かす時に使う。nix-eda の ngspice は容量のモデル（F_CSIO）を読めない。
                nix-eda.inputs.nixpkgs.legacyPackages.${system}.ngspice
                pkgs.xterm
                pkgs.gnused
              ]
              ++ pkgs.lib.optional (!mac) pkgs.procps;
              shellHook = ''
                export PDK_ROOT="${pdkRoot}"
                export PDK="TR-1um"
                export KLAYOUT_PATH="${pdkRoot}/TR-1um/libs.tech/klayout"
                export KLAYOUT_HOME="$HOME/.klayout-TR-1um"
                mkdir -p "$KLAYOUT_HOME"
                if [ ! -f "$KLAYOUT_HOME/klayoutrc" ]; then
                  install -m 644 "${tr1um}/libs.tech/klayout/klayoutrc" "$KLAYOUT_HOME/klayoutrc"
                fi
              '';
            }
            # 試験は画面の画素を指すので、Mac と同じ日本語の画面を、幅の近い書体で出す。
            // pkgs.lib.optionalAttrs (!mac) {
              FONTCONFIG_FILE = fonts;
              LANG = "ja_JP.UTF-8";
              LC_CTYPE = "C.UTF-8";
            }
          );
        };

      each = part: lib.genAttrs systems (system: (environment system).${part});
    in
    {
      devShells = each "devShells";
      packages = each "packages";
    };
}
