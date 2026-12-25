// SPDX-License-Identifier: GPL-2.0-or-later
// Benchmarks a real KLayout canvas. Paint completion is observed after the
// widget returns from Qt's paint dispatch, without forcing repaints.
#include "layLayoutViewBase.h"
#include "layLayoutCanvas.h"
#include "dbRecursiveShapeIterator.h"
#include "dbManager.h"
#include <QApplication>
#include <QCloseEvent>
#include <QElapsedTimer>
#include <QLabel>
#include <QMessageBox>
#include <QPushButton>
#include <QScreen>
#include <QVBoxLayout>
#include <QTimer>
#include <QWheelEvent>
#include <QWidget>
#include <QWindow>
#include <cstdio>
#include <cassert>
#include <dlfcn.h>
#include <fstream>
#include <iostream>
#include <iomanip>
#include <sstream>

enum Action { Pan, Scroll, Pinch, Actions };
static const char *names[Actions] = {"pan", "scroll", "pinch"};
static constexpr int samples_per_action = 120;

enum Channel { RightDrag, RightScroll, ScrollZoom, PinchZoom, WheelZoom, MiddleDrag, Channels };
static const char *channels[Channels] = {"right-drag", "right-scroll", "scroll", "pinch", "mouse-wheel", "middle-drag"};

struct Sample
{
  Action action;
  qint64 input, painted;
  double dx, dy, zoom, anchor_error;
  int frame;
  bool spontaneous;
  db::DPoint target;
  Channel channel;
  bool direct = true, momentum = false;
  double painted_mag = 0, shift = 0, input_mag = 0;
  QInputDevice::DeviceType device = QInputDevice::DeviceType::Unknown;
};

class Updates : public tl::Object
{
public:
  const std::vector<Sample> *samples;
  size_t applied = 0;
  void changed () { applied = samples->size (); }
};

class Benchmark : public QApplication
{
public:
  Benchmark (int &argc, char **argv) : QApplication (argc, argv) { clock.start (); }

  lay::LayoutCanvas *canvas = nullptr;
  lay::LayoutViewBase *view = nullptr;
  std::vector<Sample> samples;
  Updates updates;
  bool live = false;
  int frames = 0;
  size_t completed = 0;
  int native_frames[Channels] = {};
  bool horizontal = false, vertical = false, momentum = false;
  int window_pinch = 0, canvas_pinch = 0, clipped = 0;

  bool begin (const std::string &filename, const std::string &description)
  {
    filename_final = filename;
    filename_partial = filename + ".partial";
    output.open (filename_partial);
    output << description;
    if (live) {
      output << " channels=6";
    }
    output << " capture=";
    capture_offset = output.tellp ();
    output << "recording\n"
           << "action,input_ns,painted_ns,dx_or_cursor_x,dy_or_cursor_y,scale,anchor_error_px,frame,spontaneous,painted_mag,channel"
           << (live ? ",center_shift_px\n" : "\n")
           << std::setprecision (15) << std::flush;
    if (live) {
      window_handle = canvas->widget ()->window ()->windowHandle ();
      trace.open (filename + ".events.tsv");
      trace << "ns\tstage\tevent\tspontaneous\tdevice\tsource\tbuttons\tbutton\tmodifiers\tx\ty\tcanvas_x\tcanvas_y"
               "\tphase\tpixel_x\tpixel_y\tangle_x\tangle_y\tgesture\tvalue\tfingers\tsampled\tapplied\tpainted\tmag\tdecision\n"
            << std::setprecision (15) << std::flush;
    }
    return output.good () && (! live || trace.good ());
  }

  void checkpoint (bool closing = false)
  {
    if (! output.is_open ()) {
      return;
    }
    for (; written < (closing ? samples.size () : completed); ++written) {
      const Sample &s = samples[written];
      output << names[s.action] << ',' << s.input << ',' << s.painted << ',' << s.dx << ',' << s.dy << ','
             << s.zoom << ',' << s.anchor_error << ',' << s.frame << ',' << s.spontaneous << ',' << s.painted_mag
             << ',' << channels[s.channel];
      if (live) {
        output << ',' << s.shift;
      }
      output << '\n';
    }
    output.flush ();
    if (live) {
      trace.flush ();
    }
  }

  int finish (bool cancelled)
  {
    window_handle = nullptr;
    checkpoint (true);
    if (live) {
      trace.close ();
    }
    const bool complete = ! cancelled && (! live || (ready () && trace.good ()));
    if (complete) {
      // Same-width replacement. Until clean shutdown even a copied partial
      // CSV must fail the acceptance check.
      output.seekp (capture_offset);
      output << "completed";
    }
    output.close ();
    if (! complete || ! output.good () || std::rename (filename_partial.c_str (), filename_final.c_str ()) != 0) {
      std::cerr << "FAIL: incomplete measurement, diagnostics in " << filename_partial << std::endl;
      return 2;
    }
    return 0;
  }

  bool ready () const
  {
    return ! samples.empty () && completed == samples.size ();
  }

  bool covered () const
  {
    return ready () && horizontal && vertical && momentum && ! middle_down &&
           *std::min_element (native_frames, native_frames + Channels) >= 30;
  }

  void fit ()
  {
    // Never attribute a fit repaint to a pending input.
    if (view && completed == samples.size ()) {
      anchor_action = Actions;
      right_down = middle_down = panning = false;
      view->zoom_fit ();
      canvas->widget ()->setFocus ();
    }
  }

  // Keep the world point from the first non-zero input, even when subsequent
  // events still have the pre-warp pointer position.
  bool zoom (Channel channel, const QPointF &pos, double scale, bool spontaneous, qint64 input, bool tail = false)
  {
    // The canvas rejects changes beyond its coordinate range. Do not
    // credit such an event with the next pan's paint or block fit forever.
    if (updates.applied == samples.size ()) {
      pending_mag = canvas->mouse_event_trans ().mag ();
    }
    const double next = pending_mag * scale;
    if (! (next > 1e-9 && next < 1e11)) {
      ++clipped;
      return false;
    }
    pending_mag = next;
    Action action = channel == PinchZoom ? Pinch : Scroll;
    if (anchor_action != action) {
      anchor_action = action;
      anchor = canvas->pixel_to_um (db::DPoint (pos.x (), pos.y ()));
    }
    samples.push_back ({action, input, 0, pos.x (), pos.y (), scale, 0, 0, spontaneous, anchor, channel, !tail, tail});
    return true;
  }

  bool eventFilter (QObject *receiver, QEvent *event) override
  {
    if (! canvas || receiver != canvas->widget ()) {
      return false;
    }
    const qint64 input = clock.nsecsElapsed ();
    const char *reason = "button";
    const size_t before = samples.size ();
    if (event->type () == QEvent::MouseButtonPress || event->type () == QEvent::MouseButtonDblClick) {
      auto *e = static_cast<QMouseEvent *> (event);
      right_down = event->type () == QEvent::MouseButtonPress && e->buttons () == Qt::RightButton &&
                   (e->modifiers () == Qt::NoModifier || e->modifiers () == Qt::MetaModifier);
      middle_down = e->buttons () == Qt::MiddleButton && e->modifiers () == Qt::NoModifier;
      drag_origin = e->position ();
      anchor_action = Actions;
    } else if (event->type () == QEvent::MouseButtonRelease) {
      auto *e = static_cast<QMouseEvent *> (event);
      if (e->button () == Qt::RightButton) {
        right_down = false;
      }
      if (e->button () == Qt::MiddleButton) {
        middle_down = false;
      }
    } else if (event->type () == QEvent::MouseMove && (right_down || middle_down)) {
      auto *e = static_cast<QMouseEvent *> (event);
      right_down &= e->buttons () == Qt::RightButton;
      middle_down &= e->buttons () == Qt::MiddleButton && e->modifiers () == Qt::NoModifier;
      const QPointF delta = e->position () - drag_origin;
      reason = right_down && panning ? "wheel-in-progress" : "zero-drag";
      if (((right_down && ! panning) || middle_down) && ! delta.isNull ()) {
        drag_origin = e->position ();
        samples.push_back ({Pan, input, 0, delta.x (), delta.y (), 1, 0, 0, e->spontaneous (),
                            center (), right_down ? RightDrag : MiddleDrag});
        anchor_action = Actions;
      }
    } else if (event->type () == QEvent::FocusOut || event->type () == QEvent::Hide || event->type () == QEvent::UngrabMouse) {
      right_down = middle_down = panning = false;
      anchor_action = Actions;
    } else if (event->type () == QEvent::KeyPress || event->type () == QEvent::Resize) {
      middle_down = false;
      anchor_action = Actions;
    } else if (event->type () == QEvent::Wheel) {
      auto *e = static_cast<QWheelEvent *> (event);
      const bool precise = e->phase () != Qt::NoScrollPhase || e->source () == Qt::MouseEventSynthesizedBySystem;
      const bool right = right_down || e->buttons () == Qt::RightButton;
      const bool tail = e->phase () == Qt::ScrollMomentum;
      if (e->phase () == Qt::ScrollBegin || !precise) {
        panning = false;
        anchor_action = Actions;
      }
      middle_down = false;
      // Hold the mode through momentum, but only count frames with the
      // explicit button bit towards the simultaneous-input minimum.
      const QPoint delta = e->pixelDelta ();
      panning |= right && ! (precise ? delta : e->angleDelta ()).isNull ();
      const bool wheel = !precise && e->deviceType () == QInputDevice::DeviceType::Mouse &&
                         e->source () == Qt::MouseEventNotSynthesized && ! right && e->buttons () == Qt::NoButton &&
                         e->modifiers () == Qt::NoModifier;
      reason = ! precise ? "mechanical-wheel" : "modified-wheel";
      if (wheel || (precise && (e->modifiers () == Qt::NoModifier ||
                               ((panning || right) && e->modifiers () == Qt::MetaModifier)) &&
                    (e->buttons () == Qt::NoButton || e->buttons () == Qt::RightButton))) {
        // Match the two different integer fields consumed on macOS.
        const int rotation = (precise ? e->angleDelta ().y () : delta.y ()) / 2;
        if (precise && (panning || right)) {
          reason = "zero-pan";
          if (! delta.isNull ()) {
            samples.push_back ({Pan, input, 0, double (delta.x ()), double (delta.y ()), 1, 0, 0,
                                e->spontaneous (), center (), RightScroll, !tail && e->buttons () == Qt::RightButton, tail});
            anchor_action = Actions;
          }
        } else if (rotation) {
          double step = 1.0 + std::min (100, std::abs (rotation)) * 0.01;
          if (! zoom (wheel ? WheelZoom : ScrollZoom, e->position (), rotation > 0 ? step : 1.0 / step,
                      e->spontaneous (), input, tail)) {
            reason = "zoom-limit";
          }
        } else if (precise) {
          reason = "zero-vertical";
        }
      }
      if (e->phase () == Qt::ScrollEnd || e->phase () == Qt::NoScrollPhase) {
        panning = false;
        anchor_action = Actions;
      }
    } else if (event->type () == QEvent::NativeGesture) {
      middle_down = false;
      auto *e = static_cast<QNativeGestureEvent *> (event);
      const float magnification = 1.0f + float (e->value ());
      reason = e->gestureType () == Qt::ZoomNativeGesture ? "zero-magnification" : "other-gesture";
      if (e->gestureType () == Qt::BeginNativeGesture || e->gestureType () == Qt::EndNativeGesture) {
        anchor_action = Actions;
        reason = "gesture-boundary";
      } else if (e->gestureType () == Qt::ZoomNativeGesture && magnification != 1.0f) {
        // Qt 6.11 QWidgetWindow::handleGestureEvent forwards the original
        // window-local event. Account for the controls above the canvas.
        QPointF pos = e->spontaneous () ? canvas->widget ()->mapFromGlobal (e->globalPosition ()) : e->position ();
        if (! zoom (PinchZoom, pos, magnification, e->spontaneous (), input)) {
          reason = "zoom-limit";
        }
      }
    }

    if (before < samples.size ()) {
      samples.back ().input_mag = canvas->mouse_event_trans ().mag ();
      samples.back ().device = static_cast<QSinglePointEvent *> (event)->deviceType ();
    }
    if (live) {
      record (event, input, false, before < samples.size () ? channels[samples.back ().channel] : reason);
    }
    return false;
  }

  bool notify (QObject *receiver, QEvent *event) override
  {
    const bool paint = event->type () == QEvent::Paint && canvas && receiver == canvas->widget ();
    if (receiver && receiver == window_handle) {
      record (event, clock.nsecsElapsed (), true, "incoming");
    }
    bool result = QApplication::notify (receiver, event);
    if (paint && completed < updates.applied) {
      const qint64 painted = clock.nsecsElapsed ();
      ++frames;
      const db::DPoint painted_center = center ();
      const Sample &first = samples[completed];
      const double mag = canvas->mouse_event_trans ().mag ();
      const double shift = first.action == Pan ? painted_center.distance (first.target) * mag : 0;
      bool single = true, direct = false, tail = false, x = false, y = false;
      for (; completed < updates.applied; ++completed) {
        Sample &s = samples[completed];
        s.painted = painted;
        s.frame = frames;
        s.painted_mag = mag;
        s.shift = shift;
        if (s.action != Pan) {
          s.anchor_error = painted_center.distance (s.target) * mag;
        }
        single &= s.channel == first.channel && s.device == first.device && s.direct == first.direct &&
                  s.momentum == first.momentum && s.spontaneous;
        direct |= s.direct;
        tail |= s.momentum;
        x |= s.direct && s.dx != 0;
        y |= s.direct && s.dy != 0;
      }
      // Keep mixed paints and cancelled displacements in latency statistics,
      // without counting them as distinct movements of either input.
      const bool moved = first.action == Pan ? shift > 1e-7 :
                         std::abs (mag - first.input_mag) > 1e-10 * std::max (mag, first.input_mag);
      using Device = QInputDevice::DeviceType;
      const bool mouse = first.channel == WheelZoom || first.channel == MiddleDrag;
      const bool expected = first.device == Device::Mouse ? (mouse || first.channel == RightDrag) :
                            first.device == Device::TouchPad && !mouse;
      if (single && moved && expected) {
        momentum |= tail;
        if (direct) {
          ++native_frames[first.channel];
          if (first.channel == RightScroll) {
            horizontal |= x;
            vertical |= y;
          }
        }
      }
    }
    return result;
  }

private:
  QElapsedTimer clock;
  Action anchor_action = Actions;
  db::DPoint anchor;
  bool right_down = false, middle_down = false, panning = false;
  QPointF drag_origin;
  db::DPoint center () const
  {
    QWidget *w = canvas->widget ();
    return canvas->pixel_to_um (db::DPoint (w->width () * 0.5, w->height () * 0.5 - 1));
  }
  double pending_mag = 0;
  std::ofstream output, trace;
  std::string filename_partial, filename_final;
  std::streampos capture_offset;
  size_t written = 0;
  QWindow *window_handle = nullptr;

  // Log only input directed at this benchmark window and its canvas. Capture
  // both sides of Qt's dispatch: a Cocoa gesture can reach the QWindow but
  // get redirected to another child widget. Do not count the window copy.
  void record (QEvent *event, qint64 time, bool window, const char *decision)
  {
    const char *kind;
    switch (event->type ()) {
    case QEvent::MouseButtonPress: kind = "press"; break;
    case QEvent::MouseButtonRelease: kind = "release"; break;
    case QEvent::MouseButtonDblClick: kind = "double"; break;
    case QEvent::MouseMove:
      if (! (static_cast<QMouseEvent *> (event)->buttons () & (Qt::RightButton | Qt::MiddleButton))) {
        return;
      }
      kind = "drag";
      break;
    case QEvent::Wheel: kind = "wheel"; break;
    case QEvent::NativeGesture: kind = "native"; break;
    default: return;
    }
    auto *e = static_cast<QSinglePointEvent *> (event);
    const QPointF pos = canvas->widget ()->mapFromGlobal (e->globalPosition ());
    const char *phase = "-", *gesture = "-";
    int source = -1, fingers = 0;
    QPointF delta;
    QPoint angle;
    double value = 0;
    if (event->type () == QEvent::Wheel) {
      auto *w = static_cast<QWheelEvent *> (event);
      source = int (w->source ());
      delta = w->pixelDelta ();
      angle = w->angleDelta ();
      switch (w->phase ()) {
      case Qt::ScrollBegin: phase = "begin"; break;
      case Qt::ScrollUpdate: phase = "update"; break;
      case Qt::ScrollMomentum: phase = "momentum"; break;
      case Qt::ScrollEnd: phase = "end"; break;
      default: phase = "none"; break;
      }
    } else if (event->type () == QEvent::NativeGesture) {
      auto *g = static_cast<QNativeGestureEvent *> (event);
      value = g->value ();
      delta = g->delta ();
      fingers = g->fingerCount ();
      switch (g->gestureType ()) {
      case Qt::BeginNativeGesture: gesture = "begin"; break;
      case Qt::EndNativeGesture: gesture = "end"; break;
      case Qt::ZoomNativeGesture:
        gesture = "zoom";
        ++(window ? window_pinch : canvas_pinch);
        break;
      case Qt::SmartZoomNativeGesture: gesture = "smart-zoom"; break;
      case Qt::RotateNativeGesture: gesture = "rotate"; break;
      case Qt::PanNativeGesture: gesture = "pan"; break;
      case Qt::SwipeNativeGesture: gesture = "swipe"; break;
      default: gesture = "other"; break;
      }
    }
    trace << time << '\t' << (window ? "window" : "canvas") << '\t' << kind << '\t' << event->spontaneous ()
          << '\t' << int (e->deviceType ()) << '\t' << source << '\t' << int (e->buttons ()) << '\t' << int (e->button ())
          << '\t' << int (e->modifiers ()) << '\t' << e->position ().x () << '\t' << e->position ().y ()
          << '\t' << pos.x () << '\t' << pos.y () << '\t' << phase << '\t' << delta.x () << '\t' << delta.y ()
          << '\t' << angle.x () << '\t' << angle.y () << '\t' << gesture << '\t' << value << '\t' << fingers
          << '\t' << samples.size () << '\t' << updates.applied << '\t' << completed
          << '\t' << canvas->mouse_event_trans ().mag () << '\t' << decision << '\n';
  }
};

#ifndef PENGUIN_BENCHMARK_TEST
class Window : public QWidget
{
public:
  explicit Window (Benchmark &app) : app (app) { }
  bool cancelled = false;

  void setup (QWidget *canvas, const QString &cell)
  {
    setWindowTitle (QString::fromUtf8 ("Penguin / %1").arg (cell));
    if (! app.live) {
      canvas->setFixedSize (1280, 800);
      setFixedSize (canvas->size ());
      return;
    }

    const QRect available = app.primaryScreen ()->availableGeometry ();
    canvas->setFixedSize (qMin (1280, available.width () - 24), qMin (800, available.height () - 180));
    auto *column = new QVBoxLayout (this);
    column->setSizeConstraint (QLayout::SetFixedSize);
    column->addWidget (new QLabel (QString::fromUtf8 (
      "右ドラッグ、右を押したまま二本指で縦横移動、右を離して縦フリック（慣性）とピンチを試します。\n"
      "通常ホイールの縦回転、中ボタンドラッグも各 30 フレーム以上。全操作を終えてから保存してください。")));
    auto *row = new QHBoxLayout ();
    auto *status = new QLabel ();
    row->addWidget (status, 1);
    auto *fit = new QPushButton (QString::fromUtf8 ("全体表示"));
    row->addWidget (fit);
    connect (fit, &QPushButton::clicked, this, [this] () { app.fit (); });
    auto *save = new QPushButton (cell == "DFFS" ? QString::fromUtf8 ("保存して次のセルへ") : QString::fromUtf8 ("保存して終了"));
    save->setEnabled (false);
    row->addWidget (save);
    column->addLayout (row);
    auto *inputs = new QLabel ();
    column->addWidget (inputs);
    auto *pipeline = new QLabel ();
    column->addWidget (pipeline);
    column->addWidget (canvas);
    connect (save, &QPushButton::clicked, this, &QWidget::close);
    auto *progress = new QTimer (this);
    connect (progress, &QTimer::timeout, this, [=] () {
      app.checkpoint ();
      const int *f = app.native_frames;
      inputs->setText (QString::fromUtf8 ("描画　右ドラッグ %1　右＋スクロール %2（横 %3／縦 %4）　縦ズーム %5　ピンチ %6")
                       .arg (f[RightDrag]).arg (f[RightScroll]).arg (app.horizontal ? "OK" : "-")
                       .arg (app.vertical ? "OK" : "-").arg (f[ScrollZoom]).arg (f[PinchZoom]));
      pipeline->setText (QString::fromUtf8 ("通常ホイール %1　中ドラッグ %2　慣性 %3　入力 %4／描画済 %5　ズーム限界で除外 %6")
                         .arg (f[WheelZoom]).arg (f[MiddleDrag]).arg (app.momentum ? "OK" : "-")
                         .arg (app.samples.size ()).arg (app.completed).arg (app.clipped));
      fit->setEnabled (app.completed == app.samples.size ());
      status->setText (app.covered () ? QString::fromUtf8 ("入力数充足。保存後に判定します")
                                      : QString::fromUtf8 ("入力不足。保存すると診断用になります"));
      save->setEnabled (app.ready ());
    });
    progress->start (125);
  }

protected:
  void closeEvent (QCloseEvent *e) override
  {
    if (app.live && ! app.covered ()) {
      if (QMessageBox::question (this, QString::fromUtf8 ("測定途中です"),
                                 QString::fromUtf8 ("必要な入力が揃っていません。不合格の診断ログとして途中保存して終了しますか？"),
                                 QMessageBox::Save | QMessageBox::Cancel, QMessageBox::Cancel) != QMessageBox::Save) {
        e->ignore ();
        return;
      }
      cancelled = ! app.ready ();
    }
    e->accept ();
  }

private:
  Benchmark &app;
};

static void replay (QWidget *w, int i)
{
  QPointF p (337.5, 248.5);
  const int count = samples_per_action;
  if (i < count) {
    int sign = (i / 30) % 2 ? -1 : 1;
    QPoint delta (7 * sign, 3 * sign);
    Qt::ScrollPhase phase = (i == 0 ? Qt::ScrollBegin : i == count - 1 ? Qt::ScrollEnd :
                             i > 99 ? Qt::ScrollMomentum : Qt::ScrollUpdate);
    QWheelEvent e (p, p, delta, 2 * delta, i < 100 ? Qt::RightButton : Qt::NoButton, Qt::NoModifier, phase, false,
                   Qt::MouseEventSynthesizedBySystem);
    QApplication::sendEvent (w, &e);
  } else if (i < 2 * count) {
    // Four separate off-center gestures. Opposite offsets keep the layout in
    // view. Send stale positions even after the first event has recentered.
    int n = i - count;
    p = QPointF (640, 399) + QPointF (137.5, -91.5) * (n < 60 ? 1 : -1);
    QPoint delta (0, (n / 30) % 2 ? -2 : 2);
    auto phase = n % 30 == 0 ? Qt::ScrollBegin : n % 30 == 29 ? Qt::ScrollEnd : Qt::ScrollUpdate;
    QWheelEvent e (p, p, delta, 2 * delta, Qt::NoButton, Qt::NoModifier, phase, false,
                   Qt::MouseEventSynthesizedBySystem);
    QApplication::sendEvent (w, &e);
  } else {
    int n = i - 2 * count;
    double value = (n / 30) % 2 == 0 ? 0.016 : 1.0 / 1.016 - 1;
    auto gesture = [=] (Qt::NativeGestureType type, double v) {
      QNativeGestureEvent e (type, QPointingDevice::primaryPointingDevice (), 2, p, p, p, v, QPointF ());
      QApplication::sendEvent (w, &e);
    };
    if (! n) {
      gesture (Qt::BeginNativeGesture, 0);
    }
    gesture (Qt::ZoomNativeGesture, value);
    if (n == count - 1) {
      gesture (Qt::EndNativeGesture, 0);
    }
  }
}

int main (int argc, char **argv)
{
  Benchmark app (argc, argv);
  if (argc != 5) {
    std::cerr << "Expected mode, file, cell, output." << std::endl;
    return 1;
  }
  if (! dlopen ("libgds2.0.dylib", RTLD_LAZY)) {
    std::cerr << dlerror () << std::endl;
    return 1;
  }
  app.live = std::string (argv[1]) == "live";
  if (! app.live && std::string (argv[1]) != "synthetic") {
    return 1;
  }
  Window window (app);
  db::Manager mgr;
  lay::LayoutViewBase view (&mgr, false, 0, lay::LayoutViewBase::LV_NoServices);
  app.canvas = view.canvas ();
  app.view = &view;
  app.canvas->init_ui (&window);
  QWidget *w = app.canvas->widget ();
  window.setup (w, QString::fromUtf8 (argv[3]));
  window.show ();
  app.processEvents ();
  view.set_synchronous (true);
  int cv = view.load_layout (argv[2], false);
  db::Layout &layout = view.cellview (cv)->layout ();
  auto selected = layout.cell_by_name (argv[3]);
  assert (selected.first);
  view.select_cell (selected.second, cv);
  view.set_max_hier_levels (99);
  view.zoom_fit ();
  view.refresh ();
  view.force_update_content ();
  app.processEvents ();
  auto &cell = layout.cell (selected.second);
  size_t shapes = 0;
  for (unsigned int l = 0; l < layout.layers (); ++l) {
    if (layout.is_valid_layer (l)) {
      for (db::RecursiveShapeIterator iter (layout, cell, l); ! iter.at_end (); ++iter) {
        ++shapes;
      }
    }
  }
  auto screen = w->grab ().toImage ();
  int changed = 0;
  for (int y = 0; y < screen.height (); ++y) {
    for (int x = 0; x < screen.width (); ++x) {
      changed += screen.pixel (x, y) != screen.pixel (0, 0);
    }
  }
  assert (changed > 1000);
  std::ostringstream desc;
  desc << "# mode=" << argv[1] << " qt=" << qVersion () << " canvas=" << w->width () << 'x' << w->height ()
      << " dpr=" << app.canvas->dpr ()
      << " cell=" << argv[3] << " shapes=" << shapes << " levels_below_top=" << cell.hierarchy_levels ()
      << " navigation=center-on-cursor initial_mag=" << std::setprecision (15) << app.canvas->mouse_event_trans ().mag ()
      << " box_um=" << view.box ().to_string () << " non_background_px=" << changed;
  if (! app.begin (argv[4], desc.str ())) {
    std::cerr << "Cannot create benchmark files" << std::endl;
    return 1;
  }
  w->installEventFilter (&app);
  app.updates.samples = &app.samples;
  app.canvas->viewport_changed_event.add (&app.updates, &Updates::changed);
  QTimer timer;
  int pos = 0;
  if (! app.live) {
    timer.setTimerType (Qt::PreciseTimer);
    QObject::connect (&timer, &QTimer::timeout, [&] () {
      replay (w, pos++);
      if (pos == samples_per_action * Actions) {
        timer.stop ();
        QTimer::singleShot (250, &app, &QApplication::quit);
      }
    });
    timer.start (16);
  }
  app.exec ();
  w->removeEventFilter (&app);
  app.view = nullptr;
  app.canvas = nullptr;
  return app.finish (window.cancelled);
}
#endif
