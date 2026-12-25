// SPDX-License-Identifier: GPL-3.0-or-later
// A drawing that is stopped right after its start leaves workers behind that
// wake up late. They took tasks of the next drawing before they were set up,
// failed with "bitmap != 0" and left the canvas locked (#359).
#include "dbLayout.h"
#include "dbManager.h"
#include "layLayoutHandle.h"
#include "layLayoutViewBase.h"
#include "layRedrawThread.h"
#include "layRedrawThreadCanvas.h"
#include "layViewport.h"

#include <QApplication>

#include <atomic>
#include <chrono>
#include <iostream>
#include <pthread.h>
#include <thread>
#include <unistd.h>

struct Canvas : lay::BitmapRedrawThreadCanvas
{
  std::atomic<int> ends {0}, planes {0};
  void signal_end_of_drawing () { ++ends; }
  // Called by the workers: let them wake up late, as they do on a busy machine.
  void initialize_plane (lay::CanvasPlane *plane, unsigned int n)
  {
    pthread_set_qos_class_self_np (QOS_CLASS_BACKGROUND, 0);
    ++planes;
    lay::BitmapRedrawThreadCanvas::initialize_plane (plane, n);
  }
};

int main (int argc, char **argv)
{
  QApplication app (argc, argv);
  db::Manager manager;
  lay::LayoutViewBase view (&manager, false, 0, lay::LayoutViewBase::LV_NoServices);
  auto *layout = new db::Layout ();
  const auto top = layout->add_cell ("TOP");
  layout->cell (top).shapes (layout->insert_layer (db::LayerProperties (1, 0))).insert (db::Box (0, 0, 1000, 1000));
  view.add_layout (new lay::LayoutHandle (layout, ""), false);

  // as many layers as a PDK shows: queueing them takes long enough for a late worker
  lay::RedrawLayerInfo layer ((lay::LayerProperties ()));
  layer.visible = layer.enabled = true;
  layer.cellview_index = 0;
  layer.layer_index = 0;
  layer.trans.assign (1, db::DCplxTrans ());
  const std::vector<lay::RedrawLayerInfo> layers (100, layer);
  std::vector<int> all;
  for (int i = 0; i < int (layers.size ()); ++i) {
    all.push_back (i);
  }
  const lay::Viewport viewport (64, 64, db::DBox (0, 0, 1, 1));
  bool failed = false;
  for (int workers : {1, 2, 4}) {
    // A canvas that stays locked stops the program here instead of blocking the suite.
    alarm (60);
    Canvas canvas;
    lay::RedrawThread redraw (&canvas, &view);
    unsigned int seed = 1;
    int drawings = 0, errors = 0;
    const auto end = std::chrono::steady_clock::now () + std::chrono::seconds (3);
    while (std::chrono::steady_clock::now () < end) {
      if (drawings++ == 0) {
        redraw.start (workers, layers, viewport, 1.0, 1.0, true);
      } else {
        // like LayoutCanvas::redraw_selected: does not wait for the first image
        redraw.restart (all);
      }
      if (int us = rand_r (&seed) % 60) {
        std::this_thread::sleep_for (std::chrono::microseconds (us));
      }
      redraw.stop ();
      errors += int (redraw.error_messages ().size ());
    }
    // the last drawing must still come to its end
    redraw.restart (all);
    ++drawings;
    redraw.wait (-1);
    errors += int (redraw.error_messages ().size ());
    redraw.terminate ();
    std::cout << workers << " redraw workers, " << drawings << " drawings: " << errors << " errors, "
              << canvas.ends << " ends" << std::endl;
    failed = failed || errors != 0 || canvas.planes == 0 || canvas.ends < drawings;
  }
  return failed;
}
