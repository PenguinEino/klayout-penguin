// SPDX-License-Identifier: GPL-2.0-or-later
// Injected QPA events can be spontaneous. This executable only runs offscreen
// and never writes a live capture header or a machine profile.
#define PENGUIN_BENCHMARK_TEST
#include "benchmark.cc"
#include <QtGui/6.11.0/QtGui/qpa/qwindowsysteminterface.h>
#include <QThread>

using QPA = QWindowSystemInterface;

int main (int argc, char **argv)
{
  if (argc != 2) {
    return 2;
  }
  qputenv ("QT_QPA_PLATFORM", "offscreen");
  Benchmark app (argc, argv);
  assert (app.platformName () == "offscreen");
  app.live = true;
  QWidget top;
  db::Manager mgr;
  lay::LayoutViewBase view (&mgr, false, 0, lay::LayoutViewBase::LV_NoServices);
  app.view = &view;
  app.canvas = view.canvas ();
  app.canvas->init_ui (&top);
  QWidget *w = app.canvas->widget ();
  w->setGeometry (0, 0, 640, 400);
  top.resize (640, 400);
  top.show ();
  app.processEvents ();
  view.set_synchronous (true);
  view.zoom_box (db::DBox (0, 0, 640, 400));
  app.processEvents ();
  assert (app.begin (argv[1], "# mode=offscreen"));
  w->installEventFilter (&app);
  app.updates.samples = &app.samples;
  app.canvas->viewport_changed_event.add (&app.updates, &Updates::changed);

  QPointingDevice pad ("test", 88, QInputDevice::DeviceType::TouchPad, QPointingDevice::PointerType::Finger,
                       QInputDevice::Capability::Position, 5, 0);
  QPA::registerInputDevice (&pad);
  auto *window = top.windowHandle ();
  const qreal dpr = window->devicePixelRatio ();
  QPointF p (120, 90);
  ulong t = 1000;
  auto mouse = [&] (QEvent::Type type, Qt::MouseButton button) {
    QPA::handleMouseEvent (window, t += 50, p * dpr, w->mapToGlobal (p) * dpr,
                           type == QEvent::MouseButtonRelease ? Qt::NoButton : button,
                           type == QEvent::MouseMove ? Qt::NoButton : button, type);
    QPA::flushWindowSystemEvents ();
  };
  auto wheel = [&] (Qt::ScrollPhase phase, QPoint pixel, QPoint angle) {
    bool precise = phase != Qt::NoScrollPhase;
    QPA::handleWheelEvent (window, t += 50, precise ? &pad : QPointingDevice::primaryPointingDevice (),
                           p * dpr, w->mapToGlobal (p) * dpr, pixel, angle, Qt::NoModifier, phase,
                           precise ? Qt::MouseEventSynthesizedBySystem : Qt::MouseEventNotSynthesized);
    QPA::flushWindowSystemEvents ();
  };
  auto gesture = [&] (Qt::NativeGestureType type, double value) {
    QPA::handleGestureEventWithRealValue (window, t += 50, &pad, type, value, p * dpr, w->mapToGlobal (p) * dpr);
    QPA::flushWindowSystemEvents ();
  };
  auto paint = [&] () {
    QThread::msleep (12);
    for (int i = 0; i < 4; ++i) {
      app.processEvents ();
    }
    app.checkpoint ();
    assert (app.samples.size () == app.completed);
  };
  wheel (Qt::NoScrollPhase, QPoint (), QPoint (0, 120));
  wheel (Qt::NoScrollPhase, QPoint (0, 1), QPoint (0, 120));
  assert (app.samples.empty ());
  for (auto button : {Qt::RightButton, Qt::MiddleButton}) {
    mouse (QEvent::MouseButtonPress, button);
    mouse (QEvent::MouseMove, button);
    for (int i = 0; i < 30; ++i) {
      p += QPointF (2, 1);
      mouse (QEvent::MouseMove, button);
      paint ();
    }
    mouse (QEvent::MouseButtonRelease, button);
  }
  assert (app.samples.size () == 60 && ! app.covered ());
  mouse (QEvent::MouseButtonPress, Qt::RightButton);
  wheel (Qt::ScrollBegin, {}, {});
  for (int i = 0; i < 30; ++i) {
    wheel (Qt::ScrollUpdate, {3, 2}, {6, 4});
    paint ();
  }
  mouse (QEvent::MouseButtonRelease, Qt::RightButton);
  wheel (Qt::ScrollMomentum, {2, 1}, {4, 2});
  paint ();
  wheel (Qt::ScrollEnd, {}, {});
  wheel (Qt::ScrollBegin, {}, {});
  for (int i = 0; i < 30; ++i) {
    const int sign = i % 2 ? -1 : 1;
    wheel (Qt::ScrollUpdate, {0, 2 * sign}, {0, 4 * sign});
    paint ();
  }
  wheel (Qt::ScrollEnd, {}, {});
  gesture (Qt::BeginNativeGesture, 0);
  for (int i = 0; i < 30; ++i) {
    gesture (Qt::ZoomNativeGesture, i % 2 ? -0.2 : 0.25);
    paint ();
  }
  gesture (Qt::EndNativeGesture, 0);
  for (int i = 0; i < 30; ++i) {
    const int sign = i % 2 ? -1 : 1;
    wheel (Qt::NoScrollPhase, {0, 20 * sign}, {0, 120 * sign});
    paint ();
  }
  for (int i = 0; i < Channels; ++i) {
    std::cout << channels[i] << ": " << app.native_frames[i] << std::endl;
    assert (app.native_frames[i] == 30);
  }
  assert (app.samples.size () == 181 && app.covered ());
  w->removeEventFilter (&app);
  app.view = nullptr;
  app.canvas = nullptr;
  return app.finish (false);
}
