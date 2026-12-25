/* SPDX-License-Identifier: GPL-2.0-or-later */
#ifndef HDR_penguinPackage
#define HDR_penguinPackage

#include "tlEnv.h"
#include "tlFileUtils.h"

#include <string>
#include <vector>

namespace penguin
{

/**
 *  @brief Lets a packaged KLayout Penguin start without any environment
 *
 *  A package has the folder "klayout-penguin" beside the program, in one of the places below.
 *  Without this folder, as in a build tree or with Nix, nothing here has any effect.
 *
 *  The variables that penguin/run takes from the Nix shell are set here, and those of other
 *  installations of KLayout, Python, Ruby and Qt are dropped, so that they do not reach this program.
 *
 *  @param args The command line in UTF-8, with the program first. The Penguin panel is added to it for a window.
 */
inline void start_package (std::vector<std::string> &args)
{
  const std::string program = tl::absolute_file_path (tl::get_app_path ());

  std::string package;
  for (const char *place : { "../share/klayout-penguin",       //  Linux
                             "../Resources/klayout-penguin",   //  macOS
                             "klayout-penguin" }) {            //  Windows
    std::string folder = tl::combine_path (tl::dirname (program), place);
    if (tl::file_exists (tl::combine_path (folder, "VERSION"))) {
      package = tl::absolute_file_path (folder);
      break;
    }
  }

  //  The official decks and the workers run in children of the editor. They are plain
  //  KLayout processes with the environment that Penguin gives them.
  if (package.empty () || tl::get_env ("PENGUIN_KLAYOUT") == program) {
    return;
  }

  for (const char *name : { "KLAYOUT_PATH", "KLAYOUT_HOME", "KLAYOUT_PYTHONPATH", "KLAYOUT_PYTHONHOME",
                            "PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE", "PYTHONPLATLIBDIR",
                            "RUBYLIB", "RUBYOPT", "GEM_HOME", "GEM_PATH",
                            "QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QT_STYLE_OVERRIDE" }) {
    if (tl::has_env (name)) {
      tl::unset_env (name);
    }
  }

  const std::string pdk = tl::combine_path (package, "pdk");
  const std::string python = tl::combine_path (package, "python");
  std::string home = tl::get_env ("PENGUIN_HOME");
  if (home.empty ()) {
    home = tl::combine_path (tl::get_home_path (), ".klayout-penguin");
  }

  tl::set_env ("PENGUIN_KLAYOUT", program);
  tl::set_env ("PDK", "TR-1um");
  tl::set_env ("PDK_ROOT", pdk);
  tl::set_env ("KLAYOUT_PATH", tl::combine_path (pdk, "TR-1um/libs.tech/klayout"));
  tl::set_env ("KLAYOUT_HOME", home);
  tl::set_env ("KLAYOUT_PYTHONPATH", tl::combine_path (package, "penguin/python"));
  if (tl::file_exists (python)) {
    tl::set_env ("KLAYOUT_PYTHONHOME", python);
  }
  //  The package itself can be read-only or signed.
  tl::set_env ("PYTHONPYCACHEPREFIX", tl::combine_path (home, "python-cache"));
  tl::set_env ("PYTHONNOUSERSITE", "1");

  for (const auto &a : args) {
    if (a == "-b" || a == "-zz") {
      return;
    }
  }
  const std::vector<std::string> panel = { "-e", "-rm", tl::combine_path (package, "penguin/start.py") };
  args.insert (args.begin () + 1, panel.begin (), panel.end ());
}

}

#endif
