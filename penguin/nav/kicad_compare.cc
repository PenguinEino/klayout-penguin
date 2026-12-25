// SPDX-License-Identifier: GPL-2.0-or-later
// Differential test. The .inc files are extracted from upstream by
// kicad_compare.sh, without changes. The small adapters below model only
// the wx input accessors, a successful platform pointer warp without
// snapping, and an unrotated 800 x 600 GAL viewport.
#include "layTrackpadNavigation.h"
#include "dbManager.h"
#include <QApplication>
#include <QEventLoop>
#include <iostream>
#include <cmath>

namespace upstream {
struct VECTOR2D {
  double x, y;
  VECTOR2D (double a = 0, double b = 0) : x(a), y(b) {}
  VECTOR2D operator+ (VECTOR2D b) const { return {x+b.x, y+b.y}; }
  VECTOR2D operator- (VECTOR2D b) const { return {x-b.x, y-b.y}; }
  VECTOR2D operator* (double k) const { return {x*k, y*k}; }
  VECTOR2D operator/ (double k) const { return {x/k, y/k}; }
  bool operator!= (VECTOR2D b) const { return x != b.x || y != b.y; }
};
using VECTOR2I = VECTOR2D;
enum { WXK_SHIFT = 1, WXK_CONTROL, WXK_ALT, wxMOUSE_WHEEL_VERTICAL, wxMOUSE_WHEEL_HORIZONTAL };
struct wxMouseEvent {
  int rotation, axis, mod;
  double mag;
  int x = 0, y = 0;
  int GetX () { return x; }
  int GetY () { return y; }
  float GetMagnification () { return mag; }
  int GetWheelRotation () { return rotation; }
  int GetWheelAxis () { return axis; }
  bool ShiftDown () { return mod == WXK_SHIFT; }
  bool ControlDown () { return mod == WXK_CONTROL; }
  bool AltDown () { return mod == WXK_ALT; }
  void Skip () {}
  void StopPropagation () {}
};
struct wxPanGestureEvent {
  VECTOR2I delta;
  VECTOR2I GetDelta () { return delta; }
};
struct Panel {
  VECTOR2D mouse;
  int warps = 0;
};
namespace KIPLATFORM { namespace UI {
bool WarpPointer (Panel *panel, int x, int y)
{
  panel->mouse = VECTOR2D (x, y);
  ++panel->warps;
  return true;
}
}}
struct View {
  VECTOR2D center = {400,300};
  double scale = 1;
  View *GetGAL () { return this; }
  VECTOR2D GetScreenPixelSize () { return {800,600}; }
  VECTOR2D GetCenter () { return center; }
  double GetScale () { return scale; }
  void SetCenter (VECTOR2D c) { center = c; }
  void SetScale (double s) { scale = s; }
  void SetScale (double s, VECTOR2D anchor) {
    center = anchor + (center-anchor)*(scale/s);
    scale = s;
  }
  VECTOR2D ToWorld (VECTOR2D v, bool position = true) {
    if (!position) return {v.x/scale, -v.y/scale};
    return center + VECTOR2D ((v.x-400)/scale, (300-v.y)/scale);
  }
};
struct CONSTANT_ZOOM_CONTROLLER {
  double m_scale;
  CONSTANT_ZOOM_CONTROLLER (double);
  double GetScaleForRotation (int);
#include "mac_scale.inc"
};
struct WX_VIEW_CONTROLS {
  struct Settings {
    bool m_horizontalPan = false, m_scrollReverseZoom = false, m_scrollReversePanH = false;
    int m_scrollModifierZoom = 0, m_scrollModifierPanH = WXK_CONTROL;
  } m_settings;
  View v;
  View *m_view = &v;
  CONSTANT_ZOOM_CONTROLLER zoom {CONSTANT_ZOOM_CONTROLLER::MAC_SCALE};
  CONSTANT_ZOOM_CONTROLLER *m_zoomController = &zoom;
  void refreshMouse (bool) {}
  Panel panel;
  Panel *m_parentPanel = &panel;
  bool IsCursorWarpingEnabled () { return true; }
  VECTOR2D GetMousePosition (bool) { return panel.mouse; }
  VECTOR2D GetCursorPosition () { return v.ToWorld (panel.mouse); }
  void CenterOnCursor ();
  void onMagnify (wxMouseEvent &);
  void onWheel (wxMouseEvent &);
  void onPanGesture (wxPanGestureEvent &);
  VECTOR2D m_dragStartPoint;
  void drag (wxMouseEvent &aEvent, VECTOR2D mousePos) {
#include "drag.inc"
  }
};
#define wxLogTrace(...)
#define KI_TRACE(...)
#include "zoom.inc"
#include "controls.inc"
#undef wxLogTrace
#undef KI_TRACE
}

int main (int argc, char **argv)
{
  QApplication app (argc, argv);
  QWidget parent;
  db::Manager manager;
  lay::LayoutViewBase layout (&manager, false, 0, lay::LayoutViewBase::LV_NoServices);
  auto canvas = layout.canvas ();
  canvas->init_ui (&parent);
  auto w = canvas->widget ();
  w->resize (800, 600);
  parent.resize (800, 600);
  parent.show ();
  QApplication::processEvents ();
  QPointF pos (177, 424);
  upstream::WX_VIEW_CONTROLS ref;
  auto &view = ref.v;
  int count = 0, failures = 0;
  double max_error = 0;
  auto reset = [&] () {
    view = upstream::View ();
    // Convert the unwarped Qt event to GAL coordinates. The KLayout
    // canvas flips about height - 1. GAL flips about height, and its
    // synthetic warp target is exactly (400, 300) in these coordinates.
    ref.panel = {{pos.x (), pos.y () + 1}, 0};
    layout.zoom_box (db::DBox (0, 0, 800, 600));
  };
  auto check = [&] (const char *what, double delta, int warps = 0) {
    QEventLoop loop;
    QTimer::singleShot (15, &loop, &QEventLoop::quit);
    loop.exec ();
    auto center = layout.box ().center ();
    double err = std::hypot (center.x () - view.center.x, center.y () - view.center.y) * view.scale;
    double scale_err = std::abs (layout.box ().width () * view.scale - 800.0);
    ++count;
    max_error = std::max (max_error, err);
    if (!(err <= 0.71 && scale_err < 1e-5) || ref.panel.warps != warps) {
      std::cerr << what << " delta " << delta << " error px " << err << " width error " << scale_err
                << " reference warps " << ref.panel.warps << " expected " << warps << "\n";
      ++failures;
    }
  };
  // Feed identical signed Cocoa deltas through the two toolkit conversions.
  // wx 3.2.8 uses floats then truncates, splits the axes, inverts X. Qt
  // Cocoa uses pixels and eighth-degrees, with a saturated coarse angle.
  for (double raw : {-120., -15., -1.75, -1., -0.75, -0.1, -0.05, 0., 0.05,
                     0.1, 0.5, 0.99, 1., 1.75, 2.25, 5., 15., 100., 120.}) {
    for (bool precise : {false, true}) {
      for (int mode = 0; mode < 5; ++mode) {
        reset ();
        const double x = mode >= 3 ? raw : 0;
        const double y = mode == 3 ? 0 : raw;
        const int mod = mode == 1 ? upstream::WXK_SHIFT : mode == 2 ? upstream::WXK_CONTROL : 0;
        const int rotation = int (float (precise ? y : y * 10));
        if (rotation) {
          upstream::wxMouseEvent evt {rotation, upstream::wxMOUSE_WHEEL_VERTICAL, mod, 0};
          ref.onWheel (evt);
        }
        if (x) {
          upstream::wxMouseEvent evt {-int (float (precise ? x : x * 10)), upstream::wxMOUSE_WHEEL_HORIZONTAL, mod, 0};
          ref.onWheel (evt);
        }
        auto key = mode == 1 ? Qt::ShiftModifier : mode == 2 ? Qt::ControlModifier : Qt::NoModifier;
        auto angle = [precise] (double d) { return precise ? int (d * 2) : qBound (-120, int (d * 10000), 120); };
        const double pixels = precise ? 1.0 : 20.0;
        QWheelEvent e (pos, pos, QPoint (int (x * pixels), int (y * pixels)), QPoint (angle (x), angle (y)),
                       Qt::NoButton, key, precise ? Qt::ScrollBegin : Qt::NoScrollPhase, false,
                       precise ? Qt::MouseEventSynthesizedBySystem : Qt::MouseEventNotSynthesized);
        QApplication::sendEvent (w, &e);
        if (precise) {
          QWheelEvent end (pos, pos, {}, {}, Qt::NoButton, key, Qt::ScrollEnd, false, Qt::MouseEventSynthesizedBySystem);
          QApplication::sendEvent (w, &end);
        }
        check (precise ? "Cocoa precise" : "Cocoa coarse", raw, rotation && !mod);
      }
    }
  }
  // Exercise both directions through the actual per-view setting.
  for (int speed = 1; speed <= 10; ++speed) {
    layout.config_set ("kicad-zoom-speed", speed);
    ref.zoom.m_scale = upstream::CONSTANT_ZOOM_CONTROLLER::MANUAL_SCALE_FACTOR * speed;
    for (int rotation : {-15, 15}) {
      reset ();
      upstream::wxMouseEvent evt {rotation, upstream::wxMOUSE_WHEEL_VERTICAL, 0, 0};
      ref.onWheel (evt);
      QWheelEvent e (pos, pos, QPoint (0, rotation), QPoint (0, 2 * rotation), Qt::NoButton,
                     Qt::NoModifier, Qt::ScrollBegin, false, Qt::MouseEventSynthesizedBySystem);
      QApplication::sendEvent (w, &e);
      QWheelEvent end (pos, pos, {}, {}, Qt::NoButton, Qt::NoModifier, Qt::ScrollEnd, false);
      QApplication::sendEvent (w, &end);
      check ("manual speed", speed, 1);
    }
  }
  layout.config_set ("kicad-zoom-speed", 0);
  ref.zoom.m_scale = upstream::CONSTANT_ZOOM_CONTROLLER::MAC_SCALE;
  for (double mag : {-0.5, -0.2, -0.001, 0.005, 0.25, 0.6}) {
    reset ();
    // Upstream onMagnify alone keeps the event anchor fixed. Penguin
    // requests recentering for pinch too, so the reference composition is
    // KiCad CenterOnCursor followed by onMagnify at the warped position.
    ref.CenterOnCursor ();
    upstream::wxMouseEvent evt {0, 0, 0, mag, int (ref.panel.mouse.x), int (ref.panel.mouse.y)};
    ref.onMagnify (evt);
    for (auto t : {Qt::BeginNativeGesture, Qt::ZoomNativeGesture, Qt::EndNativeGesture}) {
      QNativeGestureEvent e (t, QPointingDevice::primaryPointingDevice (), 2, pos, pos, pos, mag, QPointF ());
      QApplication::sendEvent (w, &e);
    }
    check ("CenterOnCursor + onMagnify", mag, 1);
  }
  for (QPoint d : {QPoint (1, 0), QPoint (-17, 33), QPoint (0, -3), QPoint (100, 0), QPoint (77, 82)}) {
    reset ();
    upstream::wxPanGestureEvent pan {{double (d.x ()), double (d.y ())}};
    ref.onPanGesture (pan);
    QMouseEvent press (QEvent::MouseButtonPress, pos, pos, Qt::RightButton, Qt::RightButton, Qt::NoModifier);
    QApplication::sendEvent (w, &press);
    for (auto phase : {Qt::ScrollBegin, Qt::ScrollEnd}) {
      QWheelEvent e (pos, pos, phase == Qt::ScrollBegin ? d : QPoint (), QPoint (), Qt::RightButton,
                     Qt::NoModifier, phase, false, Qt::MouseEventSynthesizedBySystem);
      QApplication::sendEvent (w, &e);
    }
    QMouseEvent release (QEvent::MouseButtonRelease, pos, pos, Qt::RightButton, Qt::NoButton, Qt::NoModifier);
    QApplication::sendEvent (w, &release);
    check ("right held + trackpad pan", d.x ());
    for (auto button : {Qt::RightButton, Qt::MiddleButton}) {
      reset ();
      upstream::wxMouseEvent evt {};
      ref.m_dragStartPoint = {pos.x (), pos.y ()};
      ref.drag (evt, {pos.x () + d.x (), pos.y () + d.y ()});
      for (auto t : {QEvent::MouseButtonPress, QEvent::MouseMove, QEvent::MouseButtonRelease}) {
        QPointF p = t == QEvent::MouseButtonPress ? pos : pos + d;
        QMouseEvent e (t, p, p, t == QEvent::MouseMove ? Qt::NoButton : button,
                       t == QEvent::MouseButtonRelease ? Qt::NoButton : button, Qt::NoModifier);
        QApplication::sendEvent (w, &e);
      }
      check ("drag", d.y ());
    }
  }
  std::cout << "Cocoa delta to wx 3.2.8 / Qt 6.11, horizontal pan disabled. KiCad references: warp-enabled onWheel, CenterOnCursor + onMagnify (Penguin pinch policy), "
            << "onPanGesture (right held), drag\n";
  std::cout << "KiCad 10.0.8 vs Qt canvas DPR " << canvas->dpr () << " cases " << count
            << " failures " << failures << " max center error (px) " << max_error << "\n";
  return failures != 0;
}
