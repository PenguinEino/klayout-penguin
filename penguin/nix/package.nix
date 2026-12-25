# SPDX-License-Identifier: GPL-3.0-or-later
# コマンド klayout-penguin。標準の KLayout に、penguin/build と同じ手順でビルドした 5 つのライブラリを重ねる。
#
# 次のどちらに置いても、このファイルから見たほかのファイルの位置は同じ。
#   - このリポジトリ: 5 つのライブラリを、その場でビルドする
#   - penguin/nix/archive が作った書庫: native/<system> にある、ビルド済みの物を使う
{
  lib,
  stdenv,
  runCommand,
  runtimeShell,
  klayout,
  python3,
  # PDK の設定を読むラッパー
  xschem,
  # TR-1um という名前のフォルダが入っているフォルダ
  pdkRoot,
  # このファイルが入っているソース一式の、/nix/store の中の場所
  source,
  version,
}:
let
  mac = stdenv.hostPlatform.isDarwin;
  system = stdenv.hostPlatform.system;

  # ライブラリは、ビルドした時の KLayout と Qt の場所を名指しする。
  stock = builtins.unsafeDiscardStringContext klayout.outPath;
  prebuiltFor = lib.fileContents (../../native + "/${system}/base");
  native =
    if !builtins.pathExists (../../native + "/${system}") then
      compiled
    else if prebuiltFor != stock then
      throw ''
        このビルド済みの klayout-penguin は、${prebuiltFor} と一緒に使う物です。${stock} とは使えません。
        入力 klayout-penguin の中の nix-eda には、follows を付けないでください。''
    else
      "${source}/native/${system}";

  compiled = klayout.overrideAttrs {
    pname = "klayout-penguin-native";
    outputs = [ "out" ];
    # Python だけを変えた時に、作り直しにならないようにする。
    src = lib.cleanSourceWith {
      name = "klayout-penguin-native-source";
      src = ../..;
      filter =
        path: _:
        let
          name = lib.removePrefix (toString ../.. + "/") path;
        in
        baseNameOf path != "unit_tests"
        && name != "src/klayout_main"
        && (
          lib.hasPrefix "src/" name
          || lib.elem name [
            "src"
            "build.sh"
            "version.sh"
            "penguin"
            "penguin/qmake"
            "penguin/nix"
            "penguin/nix/compile"
          ]
        );
    };
    patches = [ ];
    postPatch = "patchShebangs penguin";
    configurePhase = "true";
    buildPhase = "JOBS=$NIX_BUILD_CORES ./penguin/nix/compile ${klayout} $out/lib";
    installPhase = ''
      mkdir -p $out/lib
      for lib in build-release/libklayout_*; do
        if [[ ! -L $lib ]]; then cp "$lib" $out/lib/; fi
      done
      echo ${klayout} >$out/base
    '';
    preFixup = "";
    # 書庫に入れてほかの場所に置けるよう、ライブラリから、この出力の場所を消す。
    postFixup = ''
      rm -r $out/nix-support
      for lib in $out/lib/*; do
        ${
          if mac then
            "install_name_tool -rpath $out/lib @loader_path $lib"
          else
            "patchelf --set-rpath \"$(patchelf --print-rpath $lib | sed \"s|$out/lib|\\$ORIGIN|\")\" $lib"
        }
      done
    '';
    dontWrapQtApps = true;
  };

  environment = "export PDK=TR-1um PDK_ROOT=${pdkRoot}";
in
runCommand "klayout-penguin-${version}"
  {
    pname = "klayout-penguin";
    inherit version;
    passthru.native = compiled;
    meta = {
      description = "描きながら DRC と接続を確かめられる、TR-1um 向けの KLayout";
      license = lib.licenses.gpl3Plus;
      mainProgram = "klayout-penguin";
    };
  }
  ''
    share=$out/share/klayout-penguin
    lib=$out/lib/klayout-penguin
    mkdir -p $out/bin $lib $share/penguin/package
    cd ${source}
    cp -r LICENSE LICENSES COPYRIGHT NOTICE.md THIRD_PARTY.md $share/
    cp -r penguin/{start.py,python,xschem} $share/penguin/
    cp -r penguin/package/{smoke.py,examples} $share/penguin/package/
    echo "KLayout Penguin ${version}" >$share/VERSION

    # 変えていないライブラリは、標準の KLayout の物を使う。読み書きの部品（db_plugins）は、db の隣に要る。
    ln -s ${klayout}/lib/{libklayout_*,db_plugins} $lib/
    for file in ${native}/lib/*; do
      file=''${file##*/}
      name=''${file%%.*}
      rm $lib/$name.*
      cp ${native}/lib/$file $lib/
      for alias in ${if mac then "$name{.0.30,.0,}.dylib" else "$name.so{.0.30,.0,}"}; do
        ln -s $file $lib/$alias
      done
    done

    cat >$out/bin/klayout-penguin <<'END'
    #!${runtimeShell}
    # ほかの KLayout、Python、Ruby、Qt のための設定が、ここに届かないようにする。
    unset KLAYOUT_PATH KLAYOUT_PYTHONPATH KLAYOUT_PYTHONHOME \
      PYTHONPATH PYTHONHOME PYTHONSTARTUP PYTHONUSERBASE PYTHONPLATLIBDIR \
      RUBYLIB RUBYOPT GEM_HOME GEM_PATH QT_PLUGIN_PATH QT_QPA_PLATFORM_PLUGIN_PATH QT_STYLE_OVERRIDE
    ${environment}
    export KLAYOUT_PATH=$PDK_ROOT/$PDK/libs.tech/klayout
    # 普段の KLayout の設定には触らない。
    export KLAYOUT_HOME=''${PENGUIN_HOME:-$HOME/.klayout-penguin}
    export KLAYOUT_PYTHONPATH=@share@/penguin/python
    export PYTHONNOUSERSITE=1 PYTHONPYCACHEPREFIX=$KLAYOUT_HOME/python-cache
    export ${if mac then "DYLD_LIBRARY_PATH" else "LD_LIBRARY_PATH"}=@lib@
    # 公式の DRC と LVS や、保存の作業は、この KLayout をもう 1 つ起動して行う。
    export PENGUIN_KLAYOUT=${klayout}/bin/klayout
    export PENGUIN_XSCHEM=''${PENGUIN_XSCHEM:-${xschem}/bin/xschem}
    # KLayout の中の Python が、KLayout を Python の本体と取り違えないようにする。
    export ${if mac then "PYTHONEXECUTABLE" else "NIX_PYTHONEXECUTABLE"}=${python3}/bin/python3
    for argument; do
      case $argument in -b | -zz) exec "$PENGUIN_KLAYOUT" "$@" ;; esac
    done
    exec "$PENGUIN_KLAYOUT" -e -rm @share@/penguin/start.py "$@"
    END

    cat >$out/bin/klayout-penguin-examples <<'END'
    #!${runtimeShell}
    # 回路図の例を新しいフォルダに作る。PDK の中の回路図は書き換えられないので、練習にはこれを使う。
    if [[ $# != 1 || $1 == -* ]]; then
      echo "使い方: klayout-penguin-examples 新しいフォルダ" >&2
      exit 2
    fi
    ${environment}
    exec ${python3}/bin/python3 -I @share@/penguin/xschem/examples.py "$1"
    END
    substituteInPlace $out/bin/* --replace-quiet @share@ $share --replace-quiet @lib@ $lib
    chmod +x $out/bin/*
  ''
