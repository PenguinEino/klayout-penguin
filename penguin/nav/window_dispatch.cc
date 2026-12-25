// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise Qt's offscreen window-to-widget dispatch, including hit testing.
#include "layTrackpadNavigation.h"
#include "dbManager.h"

#include <QApplication>
#include <QDebug>
#include <QtGui/6.11.0/QtGui/qpa/qwindowsysteminterface.h>
#include <cmath>

using QPA = QWindowSystemInterface;

class Dispatch : public QObject
{
public:
  explicit Dispatch (QWidget *canvas)
    : widget (canvas), window (canvas->window ()->windowHandle ()), dpr (window->devicePixelRatio ())
  {
    window->installEventFilter (this);
    widget->installEventFilter (this);
  }

  void mouse (QEvent::Type type, QPointF point)
  {
    prepare (type, point);
    QPA::handleMouseEvent (window, ++timestamp, local * dpr, global * dpr,
                           type == QEvent::MouseButtonRelease ? Qt::NoButton : Qt::RightButton,
                           type == QEvent::MouseMove ? Qt::NoButton : Qt::RightButton, type);
    flush ();
  }

  void gesture (QPointF point, Qt::NativeGestureType kind, double value = 0)
  {
    prepare (QEvent::NativeGesture, point);
    gesture_type = kind;
    QPA::handleGestureEventWithRealValue (window, ++timestamp, QPointingDevice::primaryPointingDevice (),
                                          kind, value, local * dpr, global * dpr);
    flush ();
  }

  void wheel (QPointF point, Qt::ScrollPhase phase, int pixels = 0, int angle = 0)
  {
    prepare (QEvent::Wheel, point);
    scroll_phase = phase;
    QPA::handleWheelEvent (window, ++timestamp, local * dpr, global * dpr, {0, pixels}, {0, angle},
                           Qt::NoModifier, phase, phase == Qt::NoScrollPhase ?
                           Qt::MouseEventNotSynthesized : Qt::MouseEventSynthesizedBySystem);
    flush ();
  }

  void check (bool ok, const char *what)
  {
    if (! ok) {
      qCritical () << what << "at" << target << "window events" << windows << "canvas events" << children;
      passed = false;
    }
  }

  bool passed = true;

private:
  QWidget *widget;
  QWindow *window;
  qreal dpr;
  ulong timestamp = 1000;
  QPointF target, local, global;
  QEvent::Type expected = QEvent::None;
  Qt::NativeGestureType gesture_type;
  Qt::ScrollPhase scroll_phase;
  int windows = 0, children = 0;

  void prepare (QEvent::Type type, QPointF point)
  {
    expected = type;
    target = point;
    local = widget->mapTo (widget->window (), target);
    global = widget->mapToGlobal (target);
    windows = children = 0;
  }

  bool eventFilter (QObject *obj, QEvent *event) override
  {
    // Ignore extra hover events from the offscreen cursor.
    if (expected == QEvent::None || event->type () != expected) {
      return false;
    }
    auto *e = static_cast<QSinglePointEvent *> (event);
    bool child = obj == widget;
    ++(child ? children : windows);
    check (e->spontaneous (), "Lost spontaneous flag");
    check (e->globalPosition () == global && widget->mapFromGlobal (e->globalPosition ()) == target,
           "Wrong global-to-canvas mapping");
    // Qt 6.11 forwards the native gesture unchanged to the child. Wheel
    // and mouse events are remapped to the child's coordinate system.
    check (e->position () == (child && expected != QEvent::NativeGesture ? target : local),
           "Unexpected event position");
    if (expected == QEvent::NativeGesture) {
      check (static_cast<QNativeGestureEvent *> (e)->gestureType () == gesture_type, "Changed gesture type");
    } else if (expected == QEvent::Wheel) {
      check (static_cast<QWheelEvent *> (e)->phase () == scroll_phase, "Changed wheel phase");
    } else if (expected == QEvent::MouseMove) {
      check (e->buttons () == Qt::RightButton, "Drag lost right button");
    }
    return false;
  }

  void flush ()
  {
    QPA::flushWindowSystemEvents ();
    // Qt may split a zero-delta scroll boundary into two events.
    check (windows > 0 && children == (widget->rect ().contains (target.toPoint ()) ? windows : 0),
           "Unexpected window-to-canvas delivery");
    expected = QEvent::None;
  }
};

int main (int argc, char **argv)
{
  // Forbid a command-line platform override even when run outside the script.
  if (argc != 1) {
    return 1;
  }
  qputenv ("QT_QPA_PLATFORM", "offscreen");
  QApplication app (argc, argv);
  if (app.platformName () != "offscreen") {
    return 1;
  }

  QWidget top;
  db::Manager mgr;
  lay::LayoutViewBase view (&mgr, false, 0, lay::LayoutViewBase::LV_NoServices);
  lay::LayoutCanvas *canvas = view.canvas ();
  canvas->init_ui (&top);
  QWidget *w = canvas->widget ();
#ifdef TEST_BASE_KLAYOUT
  new lay::TrackpadNavigation (&view);
#endif
  top.setGeometry (43, 51, 900, 700);
  w->setGeometry (37, 63, 800, 600);
  top.show ();
  app.processEvents ();

  Dispatch input (w);
  input.check (canvas->dpr () == qEnvironmentVariableIntValue ("QT_SCALE_FACTOR"), "Incorrect test scale");
  const db::DBox original (0, 0, 800, 600);
  view.zoom_box (original);
  const QPointF p (177, 224);
  const db::DPoint anchor = canvas->pixel_to_um (db::DPoint (p.x (), p.y ()));
  auto check_zoom = [&] (const char *name, double factor) {
    const double error = canvas->pixel_to_um (db::DPoint (400, 299)).distance (anchor) * canvas->mouse_event_trans ().mag ();
    qInfo () << name << "DPR" << canvas->dpr () << "zoom" << original.width () / view.box ().width () << "center error (px)" << error;
    input.check (std::abs (view.box ().width () * factor - original.width ()) < 1e-6, "Wrong zoom factor");
    input.check (error <= 0.71 / canvas->dpr (), "Missed canvas center");
    view.zoom_box (original);
  };

  auto pinch = [&] (QPointF point) {
    input.gesture (point, Qt::BeginNativeGesture);
    input.gesture (point, Qt::ZoomNativeGesture, 0.25);
    input.gesture (point, Qt::EndNativeGesture);
  };
  // Same gesture above the canvas reaches the window only.
  pinch (QPointF (177, -20));
  input.check (view.box () == original, "Pinch outside canvas changed view");
  pinch (p);
  check_zoom ("pinch", 1.25);

  input.mouse (QEvent::MouseButtonPress, p);
  input.mouse (QEvent::MouseMove, p + QPointF (1, 0));
  input.check (view.box () == db::DBox (-1, 0, 799, 600), "First drag pixel ignored");
  input.mouse (QEvent::MouseMove, p + QPointF (7, -3));
  input.mouse (QEvent::MouseButtonRelease, p + QPointF (7, -3));
  input.check (view.box () == db::DBox (-7, -3, 793, 597), "Wrong right drag displacement");
  view.zoom_box (original);

  input.wheel (p, Qt::ScrollBegin);
  input.wheel (p, Qt::ScrollUpdate, 25, 50);
  input.wheel (p, Qt::ScrollMomentum, 0, 24);
  input.wheel (p, Qt::ScrollEnd);
  check_zoom ("phased wheel", 1.25 * 1.12);

  input.wheel (p, Qt::NoScrollPhase, 20, 120);
  check_zoom ("ordinary wheel", 1.10);
  if (! input.passed) {
    return 1;
  }
  qInfo () << "Spontaneous pinch, right drag and both wheel paths reached the canvas at DPR" << canvas->dpr ();
  return 0;
}
