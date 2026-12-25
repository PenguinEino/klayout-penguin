// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the registered macOS page and KLayout XML reader/writer offscreen.
#include "layDispatcher.h"
#include "layPluginConfigPage.h"
#include <QApplication>
#include <QCheckBox>
#include <QLabel>
#include <QLineEdit>
#include <QPushButton>
#include <QRadioButton>
#include <QSpinBox>
#include <QTemporaryDir>
#include <cassert>
#include <dlfcn.h>
#include <fstream>
#include <iostream>

int main (int argc, char **argv)
{
  QApplication app (argc, argv);
  if (! dlopen ("libklayout_layui.0.dylib", RTLD_NOW)) {
    std::cerr << dlerror () << std::endl;
    return 1;
  }
  QWidget parent;
  lay::ConfigPage *page = nullptr;
  using Registry = tl::Registrar<lay::PluginDeclaration>;
  for (auto p = Registry::begin (); p != Registry::end (); ++p) {
    if (p.current_name () == "LayoutViewConfig") {
      for (auto entry : p->config_pages (&parent)) {
        if (entry.first == "Navigation|Zoom And Pan") page = entry.second;
      }
    }
  }
  assert (page);
  auto mode = page->findChild<QCheckBox *> ("alt_mouse_wheel_mode_cbx");
  auto edge = page->findChild<QCheckBox *> ("edge_auto_pan");
  auto speed = page->findChild<QSpinBox *> ("kicad_zoom_speed_sb");
  auto distance = page->findChild<QLineEdit *> ("pan_distance_le");
  auto reset = page->findChild<QPushButton *> ("restore_navigation");
  auto paste = page->findChild<QRadioButton *> ("paste_pan_rb");
  auto bindings = page->findChild<QLabel *> ("scroll_bindings");
  auto drag = page->findChild<QLabel *> ("drag_bindings");
  assert (drag && !drag->isHidden () && drag->text ().contains ("Option") && drag->text ().contains ("Esc"));
  QTemporaryDir tmp;
  assert (tmp.isValid ());
  auto file = tmp.filePath ("config.xml").toStdString ();
  std::ofstream (file) << "<config><mouse-wheel-mode>1</mouse-wheel-mode><pan-distance>0.25</pan-distance>"
                          "<paste-display-mode>1</paste-display-mode></config>";
  {
    lay::Dispatcher root;
    assert (root.read_config (file));
    page->setup (&root);
    assert (mode->isChecked () && speed->value () == 0 && distance->text () == "25" && paste->isChecked ());
    assert (edge && !edge->isHidden () && !edge->isChecked ());
    edge->click ();
    auto old = bindings->text ();
    mode->click ();
    assert (!bindings->text ().isEmpty () && old != bindings->text ());
    speed->setValue (4);
    distance->setText ("0");
    bool rejected = false;
    try { page->commit (&root); } catch (const tl::Exception &) { rejected = true; }
    assert (root.config_get ("edge-auto-pan") == "false");
    assert (rejected && root.config_get ("mouse-wheel-mode") == "1" && root.config_get ("kicad-zoom-speed") == "0");
    distance->setText ("20");
    page->commit (&root);
    assert (root.write_config (file));
  }
  {
    lay::Dispatcher root;
    assert (root.read_config (file));
    page->setup (&root);
    assert (edge->isChecked ());
    assert (!mode->isChecked () && speed->value () == 4 && distance->text () == "20");
    mode->click ();
    reset->click ();
    assert (!edge->isChecked ());
    assert (!mode->isChecked () && speed->value () == 0 && distance->text () == "15" && paste->isChecked ());
    assert (root.config_get ("kicad-zoom-speed") == "4");
    page->commit (&root);
    assert (root.write_config (file));
  }
  lay::Dispatcher restored;
  assert (restored.read_config (file));
  page->setup (&restored);
  assert (!mode->isChecked () && speed->value () == 0 && distance->text () == "15" && paste->isChecked ());
  assert (!edge->isChecked ());
  restored.config_set ("kicad-zoom-speed", 99);
  page->setup (&restored);
  assert (speed->value () == 0);
  std::cout << "Navigation settings passed" << std::endl;
}
