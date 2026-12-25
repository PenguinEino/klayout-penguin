// SPDX-License-Identifier: GPL-2.0-or-later
// Send native events to a real canvas. Standalone mode uses the same event
// filter against the base KLayout libraries to avoid rebuilding the full fork.
#include "layTrackpadNavigation.h"
#include "dbManager.h"

#include <QApplication>
#include <QEventLoop>
#include <cassert>
#include <dlfcn.h>
#include <iostream>

static void wheel (QWidget *w, Qt::ScrollPhase phase, int x = 0, int y = 0, bool inverted = false, Qt::MouseButtons buttons = Qt::RightButton)
{
  QPointF p (351, 105);
  QWheelEvent event (p, p, QPoint (x, y), QPoint (2 * x, 2 * y),
                     buttons, Qt::NoModifier, phase, inverted, Qt::MouseEventSynthesizedBySystem);
  event.ignore ();
  QApplication::sendEvent (w, &event);
  assert (event.isAccepted ());
}

static void pinch (QWidget *w, Qt::NativeGestureType type, double amount = 0)
{
  QPointF p (177, 424);
  QNativeGestureEvent event (type, QPointingDevice::primaryPointingDevice (), 2, p, p, p, amount, QPointF ());
  event.ignore ();
  QApplication::sendEvent (w, &event);
  assert (event.isAccepted ());
}

// Record what an active editor receives across viewport updates. The actual
// routing state machine is tested separately by the editor integration tests.
class EditingService : public lay::ViewService
{
public:
  explicit EditingService (lay::LayoutCanvas *c) : ViewService (c) { }
  db::DPoint moved, clicked;
  std::vector<unsigned> keys;
  bool key_event (unsigned key, unsigned) override
  {
    keys.push_back (key);
    return true;
  }
  bool mouse_move_event (const db::DPoint &p, unsigned, bool priority) override
  {
    moved = p;
    return priority;
  }
  bool mouse_click_event (const db::DPoint &p, unsigned, bool priority) override
  {
    clicked = p;
    return priority;
  }
};

static void mouse (QWidget *w, QEvent::Type kind, QPointF p, Qt::MouseButton button, Qt::KeyboardModifiers mods = Qt::NoModifier)
{
  QMouseEvent e (kind, p, p, kind == QEvent::MouseMove ? Qt::NoButton : button,
                 kind == QEvent::MouseButtonRelease ? Qt::NoButton : button, mods);
  QApplication::sendEvent (w, &e);
}

static void wait_for_frame ()
{
  QEventLoop loop;
  QTimer::singleShot (24, &loop, &QEventLoop::quit);
  loop.exec ();
}

int main (int argc, char **argv)
{
  QApplication app (argc, argv);
  if (argc > 1 && ! dlopen ("libgds2.0.dylib", RTLD_LAZY)) {
    std::cerr << dlerror () << std::endl;
    return 1;
  }
  QWidget parent;
  db::Manager mgr;
  lay::LayoutViewBase view (&mgr, false, 0, lay::LayoutViewBase::LV_NoServices);
  lay::LayoutCanvas *canvas = view.canvas ();
  canvas->init_ui (&parent);
  QWidget *w = canvas->widget ();
#ifdef TEST_BASE_KLAYOUT
  new lay::TrackpadNavigation (&view);
#endif
  w->resize (800, 600);
  parent.resize (800, 600);
  parent.show ();
  QApplication::processEvents ();

  const db::DBox original (0, 0, 800, 600);
  view.zoom_box (original);
  wheel (w, Qt::ScrollBegin);
  wheel (w, Qt::ScrollEnd);
  assert (view.box () == original && ! view.has_prev_display_state ());

  for (bool cancel : {true, false}) {
    mouse (w, QEvent::MouseButtonPress, QPointF (100, 100), Qt::RightButton, Qt::AltModifier);
    mouse (w, QEvent::MouseMove, QPointF (500, 400), Qt::RightButton, Qt::AltModifier);
    assert (view.zoom_service ()->drawing_box ());
    if (cancel) {
      QKeyEvent escape (QEvent::KeyPress, Qt::Key_Escape, Qt::AltModifier);
      QApplication::sendEvent (w, &escape);
      assert (!view.zoom_service ()->drawing_box ());
    }
    mouse (w, QEvent::MouseButtonRelease, QPointF (500, 400), Qt::RightButton, Qt::AltModifier);
    if (cancel) {
      assert (view.box () == original && !view.has_prev_display_state ());
    } else {
      assert (std::abs (view.box ().width () - 400) < 1e-6);
      view.prev_display_state ();
      assert (view.box () == original);
    }
  }

  wheel (w, Qt::ScrollBegin, 13, -22);
  wheel (w, Qt::ScrollUpdate, -1, 0);
  wait_for_frame ();
  assert (view.box () == db::DBox (-12, -22, 788, 578));
  wheel (w, Qt::ScrollMomentum, 4, 3);
  wheel (w, Qt::ScrollEnd);
  assert (view.box () == db::DBox (-16, -19, 784, 581));
  view.prev_display_state ();
  assert (view.box () == original && ! view.has_prev_display_state ());

  // QT already supplied the signed deltas. Do not reverse natural scrolling twice.
  wheel (w, Qt::ScrollBegin, -9, 7, true);
  wheel (w, Qt::ScrollEnd);
  assert (view.box () == db::DBox (9, 7, 809, 607));
  view.prev_display_state ();

  const db::DPoint cursor (177, 424);
  const db::DPoint center (400, 299);
  db::DPoint anchor = canvas->pixel_to_um (cursor);
  // Off-center phased strokes use a single warp. Remaining queued events
  // can have the same pre-warp coordinates and must keep the center fixed.
  auto scroll = [w] (Qt::ScrollPhase phase, int x, int y) {
    wheel (w, phase, x, y, false, Qt::NoButton);
  };
  db::DPoint target = canvas->pixel_to_um (db::DPoint (351, 105));
  scroll (Qt::ScrollBegin, 0, 0);
  scroll (Qt::ScrollUpdate, 3, 25);
  scroll (Qt::ScrollUpdate, -4, 60);
  scroll (Qt::ScrollEnd, 0, 0);
  assert (std::abs (view.box ().width () - 400) < 1e-6);
  assert (canvas->pixel_to_um (center).distance (target) < 1e-6);
  view.prev_display_state ();
  assert (view.box () == original);
  view.config_set ("kicad-zoom-speed", 4);
  scroll (Qt::ScrollBegin, 0, 25);
  scroll (Qt::ScrollEnd, 0, 0);
  assert (std::abs (view.box ().width () * 1.10 - 800) < 1e-6);
  view.prev_display_state ();
  view.mouse_wheel_mode (1);
  scroll (Qt::ScrollBegin, 13, -22);
  scroll (Qt::ScrollEnd, 0, 0);
  assert (view.box () == db::DBox (-13, -22, 787, 578));
  view.prev_display_state ();
  view.mouse_wheel_mode (0);
  pinch (w, Qt::BeginNativeGesture);
  pinch (w, Qt::ZoomNativeGesture, 0.25);
  pinch (w, Qt::ZoomNativeGesture, 0.6);
  pinch (w, Qt::EndNativeGesture);
  assert (std::abs (view.box ().width () - 800.0 / 1.25 / (1.0f + 0.6f)) < 1e-6);
  assert (canvas->pixel_to_um (center).distance (anchor) * canvas->mouse_event_trans ().mag () < 0.71 / canvas->dpr ());
  view.prev_display_state ();
  assert (view.box () == original && ! view.has_prev_display_state ());

  view.config_set ("kicad-zoom-speed", 0);

  // Long pinch sequences must not accumulate rounding error.
  pinch (w, Qt::BeginNativeGesture);
  for (int i = 0; i < 80; ++i) {
    pinch (w, Qt::ZoomNativeGesture, 0.005);
    if (i % 10 == 0) {
      wait_for_frame ();
    }
  }
  pinch (w, Qt::EndNativeGesture);
  double distance_px = canvas->pixel_to_um (center).distance (anchor) * canvas->mouse_event_trans ().mag ();
  assert (distance_px <= 0.71 / canvas->dpr ());
  view.prev_display_state ();
  assert (view.box () == original && ! view.has_prev_display_state ());

  // The KiCad drag controller accumulates successive logical pixel deltas.
  mouse (w, QEvent::MouseButtonPress, QPointF (177, 424), Qt::MiddleButton);
  mouse (w, QEvent::MouseMove, QPointF (193, 400), Qt::MiddleButton);
  mouse (w, QEvent::MouseMove, QPointF (202, 411), Qt::MiddleButton);
  mouse (w, QEvent::MouseButtonRelease, QPointF (202, 411), Qt::MiddleButton);
  assert (canvas->pixel_to_um (db::DPoint (202, 411)).distance (anchor) < 1e-6);
  view.prev_display_state ();
  assert (view.box () == original);

  // A pending frame must not undo a programmatic zoom-to-selection.
  wheel (w, Qt::ScrollBegin, 10, 10);
  wheel (w, Qt::ScrollUpdate, 10, 10);
  view.zoom_box (original);
  wait_for_frame ();
  wheel (w, Qt::ScrollEnd);
  assert (view.box () == original);

  // Even ordinary wheels can have a pixelDelta under Cocoa.
  QPointF p (351, 105);
  QWheelEvent notch (p, p, QPoint (0, 20), QPoint (0, 120), Qt::NoButton, Qt::NoModifier, Qt::NoScrollPhase, false);
  QApplication::sendEvent (w, &notch);
  assert (canvas->pixel_to_um (center).distance (target) * canvas->mouse_event_trans ().mag () < 0.71 / canvas->dpr ());
  assert (std::abs (view.box ().width () - 800.0 / 1.1) < 1e-6);
  view.prev_display_state ();
  assert (view.box () == original);

  // KiCad's macOS wheel zoom is proportional, bounded and reciprocal.
  auto discrete = [w, p] (QPoint angle, Qt::KeyboardModifiers modifiers) {
    QWheelEvent event (p, p, 2 * angle, angle, Qt::NoButton, modifiers, Qt::NoScrollPhase, false);
    QApplication::sendEvent (w, &event);
  };
  discrete (QPoint (0, 25), Qt::NoModifier);
  assert (std::abs (view.box ().width () - 640.0) < 1e-6);
  discrete (QPoint (0, -25), Qt::NoModifier);
  assert (std::abs (view.box ().width () - 800.0) < 1e-6);
  view.zoom_box (original);
  discrete (QPoint (120, 0), Qt::NoModifier);
  assert (view.box () == original);
  discrete (QPoint (0, 120), Qt::ControlModifier);
  assert (view.box () == db::DBox (-96, 0, 704, 600));
  view.prev_display_state ();
  assert (view.box () == original);
  discrete (QPoint (0, 120), Qt::ShiftModifier);
  assert (view.box () == db::DBox (0, 72, 800, 672));
  view.mouse_wheel_mode (1);
  discrete (QPoint (0, -120), Qt::NoModifier);
  assert (view.box () == original);
  view.mouse_wheel_mode (0);

  view.set_global_trans (db::DCplxTrans (1.0, 90.0, true, db::DVector ()));
  anchor = canvas->pixel_to_um (cursor);
  wheel (w, Qt::ScrollBegin, 7, -19);
  wheel (w, Qt::ScrollEnd);
  assert (canvas->pixel_to_um (cursor + db::DVector (7, -19)).distance (anchor) < 1e-6);

  {
    EditingService tool (canvas);
    canvas->activate (&tool);
    QPointF pos (177, 424);
    mouse (w, QEvent::MouseMove, pos, Qt::NoButton);
    wheel (w, Qt::ScrollBegin, -3, 7);
    wheel (w, Qt::ScrollUpdate, 2, 4);
    mouse (w, QEvent::MouseButtonPress, pos, Qt::LeftButton);
    mouse (w, QEvent::MouseButtonRelease, pos, Qt::LeftButton);
    assert (tool.moved.distance (canvas->pixel_to_um (cursor)) < 1e-6);
    assert (tool.clicked.distance (tool.moved) < 1e-6);
    const db::DPoint target = tool.clicked;
    pinch (w, Qt::BeginNativeGesture);
    pinch (w, Qt::ZoomNativeGesture, 0.2);
    pinch (w, Qt::ZoomNativeGesture, 0.1);
    for (auto key : {Qt::Key_Backspace, Qt::Key_Escape, Qt::Key_Left}) {
      QKeyEvent e (QEvent::KeyPress, key, Qt::NoModifier);
      QApplication::sendEvent (w, &e);
    }
    assert (tool.keys == std::vector<unsigned> ({Qt::Key_Backspace, Qt::Key_Escape, Qt::Key_Left}));
    assert (canvas->pixel_to_um (center).distance (target) * canvas->mouse_event_trans ().mag () < 0.71 / canvas->dpr ());
    assert (canvas->mouse_position () == center);
    assert (tool.moved.distance (canvas->pixel_to_um (center)) < 1e-6);
    tool.clicked = db::DPoint (-1, -1);
    double width = view.box ().width ();
    mouse (w, QEvent::MouseButtonPress, pos, Qt::RightButton);
    scroll (Qt::ScrollBegin, 12, 7);
    mouse (w, QEvent::MouseButtonRelease, pos, Qt::RightButton);
    scroll (Qt::ScrollMomentum, -4, 3);
    scroll (Qt::ScrollEnd, 0, 0);
    assert (tool.clicked == db::DPoint (-1, -1));
    assert (std::abs (view.box ().width () - width) < 1e-6);
    // A zero-pixel scroll boundary must not swallow a right click.
    mouse (w, QEvent::MouseButtonPress, pos, Qt::RightButton);
    scroll (Qt::ScrollBegin, 0, 0);
    scroll (Qt::ScrollEnd, 0, 0);
    mouse (w, QEvent::MouseButtonRelease, pos, Qt::RightButton);
    assert (tool.clicked.distance (canvas->pixel_to_um (cursor)) < 1e-6);
    tool.clicked = db::DPoint (-1, -1);
    // Plain right click must still reach the active editor exactly once.
    mouse (w, QEvent::MouseButtonPress, pos, Qt::RightButton);
    mouse (w, QEvent::MouseButtonRelease, pos, Qt::RightButton);
    assert (tool.clicked.distance (canvas->pixel_to_um (cursor)) < 1e-6);
    canvas->activate (nullptr);
  }

  if (argc > 1) {
    // Exercise an actual redraw, layout hierarchy and fractional micron scale.
    view.set_global_trans (db::DCplxTrans ());
    view.set_synchronous (true);
    view.load_layout (argv[1], false);
    view.zoom_fit ();
    view.refresh ();
    QApplication::processEvents ();
    const db::DBox start = view.box ();
    anchor = canvas->pixel_to_um (cursor);
    wheel (w, Qt::ScrollBegin);
    for (int i = 0; i < 40; ++i) {
      wheel (w, Qt::ScrollUpdate, 2, -1);
      if (i == 20) {
        wait_for_frame ();
      }
    }
    wheel (w, Qt::ScrollEnd);
    assert (canvas->pixel_to_um (cursor + db::DVector (80, -40)).distance (anchor) < 1e-6);
    view.prev_display_state ();
    assert (view.box ().equal (start));
    pinch (w, Qt::BeginNativeGesture);
    pinch (w, Qt::ZoomNativeGesture, 0.2);
    pinch (w, Qt::EndNativeGesture);
    QApplication::processEvents ();
    assert (std::abs (view.box ().width () * (1.0f + 0.2f) - start.width ()) < 1e-6);
    assert (canvas->pixel_to_um (center).distance (anchor) * canvas->mouse_event_trans ().mag () < 0.71 / canvas->dpr ());
#ifndef TEST_BASE_KLAYOUT
    // A pause without a ScrollEnd must restore the full-resolution canvas.
    const QImage native = w->grab ().toImage ();
    wheel (w, Qt::ScrollBegin, 5, -5);
    // Check before the event loop runs. A slow redraw can outlast the 80 ms preview.
    assert (w->property ("klayoutTrackpadPreview").toBool () == (canvas->dpr () > 1));
    wait_for_frame ();
    assert (w->grab ().toImage () != native);
    wheel (w, Qt::ScrollUpdate, -5, 5);
    QEventLoop loop;
    QTimer::singleShot (150, &loop, &QEventLoop::quit);
    loop.exec ();
    assert (! w->property ("klayoutTrackpadPreview").toBool ());
    assert (w->grab ().toImage () == native);
    wheel (w, Qt::ScrollEnd);
#endif
    std::cout << "GDS navigation passed for " << argv[1] << std::endl;
  }
#ifndef TEST_BASE_KLAYOUT
  view.clear_states ();
  view.config_set ("display-history-limit", 4);
  for (int i = 0; i < 8; ++i) {
    wheel (w, Qt::ScrollBegin, 1, 0);
    wheel (w, Qt::ScrollEnd);
  }
  for (int i = 0; i < 3; ++i) {
    assert (view.has_prev_display_state ());
    view.prev_display_state ();
  }
  assert (! view.has_prev_display_state ());
  assert (view.has_next_display_state ());
  wheel (w, Qt::ScrollBegin, 0, 1);
  wheel (w, Qt::ScrollEnd);
  assert (! view.has_next_display_state ());
#endif
  std::cout << "Trackpad navigation passed at DPR " << canvas->dpr () << std::endl;
}
