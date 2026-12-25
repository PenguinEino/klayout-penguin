// SPDX-License-Identifier: GPL-2.0-or-later
#ifndef HDR_layTrackpadNavigation
#define HDR_layTrackpadNavigation

#include "layKiCadViewControls.h"
#include "layLayoutCanvas.h"
#include "layLayoutViewBase.h"
#include "layZoomBox.h"

#include <QApplication>
#include <QCursor>
#include <QElapsedTimer>
#include <QTimer>
#include <QVariant>
#include <QWheelEvent>
#include <QWidget>

namespace lay
{

//  Map Qt Cocoa input to KiCad view controls, preserving modified tool bindings
//  and the user's alternate wheel mode.
class TrackpadNavigation : public QObject
{
public:
  TrackpadNavigation (LayoutViewBase *view)
    : QObject (view->canvas ()->widget ()), mp_view (view), m_started (false)
  {
    m_frame.setSingleShot (true);
    m_frame.setTimerType (Qt::PreciseTimer);
    connect (&m_frame, &QTimer::timeout, this, &TrackpadNavigation::flush);
    m_idle.setSingleShot (true);
    connect (&m_idle, &QTimer::timeout, this, &TrackpadNavigation::restore);
    connect (&m_edge, &QTimer::timeout, this, &TrackpadNavigation::edge_step);
    parent ()->installEventFilter (this);
  }

private:
  tl::weak_ptr<LayoutViewBase> mp_view;
  kicad::VIEW_CONTROLS m_controls;
  QTimer m_frame, m_idle, m_edge;
  QPointF m_edge_delta;
  QElapsedTimer m_last;
  bool m_started;
  bool m_zoom_escape = false;
  bool m_centered = false;
  enum Chord { NoChord, SuppressChord, FinishLeftDrag };
  Chord m_chord = NoChord;
  bool m_right_pressed = false;
  enum RightAction { PendingClick, RightDrag, RightScroll };
  RightAction m_right_action = PendingClick;
  bool m_pan_sequence = false;
  bool m_scrolling = false;
  bool m_native_gesture = false;
  QPointF m_right_origin;
  db::DCplxTrans m_screen_to_um, m_expected;

  bool edge_allowed ()
  {
    // Only an editor with a live draft opts in. Never infer a drag from
    // the selected tool or start scrolling during ordinary hover.
    return m_chord == NoChord && ! m_scrolling && ! m_native_gesture && mp_view && mp_view->widget () &&
           mp_view->widget ()->property ("penguinLiveEdit").toBool () &&
           mp_view->config_get ("edge-auto-pan") == "true" &&
           mp_view->canvas ()->widget ()->isActiveWindow () &&
           ! QApplication::activeModalWidget () && ! QApplication::activePopupWidget () &&
           mp_view->zoom_service () && mp_view->zoom_service ()->enabled () &&
           ! mp_view->zoom_service ()->drawing_box ();
  }

  void stop_edge ()
  {
    if (m_edge.isActive ()) {
      m_edge.stop ();
      finish ();
    }
  }

  void edge_step ()
  {
    if (! edge_allowed ()) {
      stop_edge ();
      return;
    }
    // mouse_event_trans replays the last logical mouse position and
    // modifiers through the normal preview path when zoom_box publishes.
    apply (m_controls.onPanGesture (m_edge_delta));
  }

  void track_edge (QMouseEvent *mouse)
  {
#if QT_VERSION >= 0x060000
    const QPointF p = mouse->position ();
#else
    const QPointF p = mouse->localPos ();
#endif
    const QSize size = mp_view->canvas ()->widget ()->size ();
    auto delta = [] (double x, int extent) {
      const double band = std::min (24.0, extent / 4.0);
      return (std::max (0.0, band - x) - std::max (0.0, x - extent + band)) / 2.0;
    };
    m_edge_delta = QPointF (delta (p.x (), size.width ()), delta (p.y (), size.height ()));
    if (m_edge_delta.isNull () || p.x () < 0 || p.y () < 0 || p.x () >= size.width () || p.y () >= size.height () ||
        mouse->buttons () & (Qt::RightButton | Qt::MiddleButton) || m_right_pressed || m_controls.dragging () ||
        ! edge_allowed ()) {
      stop_edge ();
    } else if (! m_edge.isActive ()) {
      finish ();
      m_edge.start (32);
    }
  }

  void track_right_drag (const QPointF &pos)
  {
    // Release can be the first sample beyond the threshold, or the last
    // increment of a drag. Keep the press origin until one logical pixel.
    const QPointF delta = pos - m_right_origin;
    if (m_right_action == RightScroll ||
        (m_right_action == PendingClick && QPointF::dotProduct (delta, delta) < 1.0)) {
      return;
    }
    if (! m_controls.dragging ()) {
      m_controls.onButton (m_right_origin, true);
    }
    m_right_action = RightDrag;
    apply (m_controls.onMotion (pos));
    m_right_origin = pos;
  }

  bool eventFilter (QObject *, QEvent *e) override
  {
    const bool enabled = mp_view && mp_view->zoom_service () && mp_view->zoom_service ()->enabled ();
    const bool lost_input = e->type () == QEvent::Hide || e->type () == QEvent::FocusOut ||
                            e->type () == QEvent::WindowDeactivate || e->type () == QEvent::UngrabMouse;
    // Interrupted streams may never deliver an end. In particular, a zero
    // delta MayBegin can turn into a click instead of a scroll.
    if (! enabled || lost_input || e->type () == QEvent::Leave || e->type () == QEvent::MouseButtonPress ||
        e->type () == QEvent::MouseButtonDblClick ||
        (e->type () == QEvent::KeyPress && static_cast<QKeyEvent *> (e)->key () == Qt::Key_Escape)) {
      m_native_gesture = false;
      m_scrolling = false;
      m_pan_sequence = false;
    }
    if (! enabled) {
      return false;
    }

    if (e->type () == QEvent::MouseMove) {
      track_edge (static_cast<QMouseEvent *> (e));
    } else if (lost_input || e->type () == QEvent::Leave || e->type () == QEvent::Resize ||
               e->type () == QEvent::MouseButtonPress || e->type () == QEvent::MouseButtonRelease ||
               e->type () == QEvent::MouseButtonDblClick || e->type () == QEvent::KeyPress ||
               e->type () == QEvent::Wheel || e->type () == QEvent::NativeGesture) {
      stop_edge ();
    }

    LayoutCanvas *canvas = mp_view->canvas ();
    // Claim the shortcut before Qt dispatches it. One physical Esc press
    // cancels only the rectangle, even if Option changes during key repeat.
    if (e->type () == QEvent::ShortcutOverride || e->type () == QEvent::KeyPress || e->type () == QEvent::KeyRelease) {
      QKeyEvent *key = static_cast<QKeyEvent *> (e);
      if (key->key () == Qt::Key_Escape) {
        if (e->type () == QEvent::KeyRelease) {
          if (! key->isAutoRepeat ()) {
            m_zoom_escape = false;
          }
        } else if (mp_view->zoom_service ()->drawing_box () || (m_zoom_escape && key->isAutoRepeat ())) {
          if (e->type () == QEvent::KeyPress) {
            m_zoom_escape = true;
            mp_view->zoom_service ()->cancel_box ();
          }
          e->accept ();
          return true;
        }
      }
    }

    if (e->type () == QEvent::Wheel) {
      QWheelEvent *wheel = static_cast<QWheelEvent *> (e);
      // Scroll ownership spans both wheel modes and momentum, independently
      // of the right-button mapping. Check the phase even for tool bindings.
      m_scrolling = wheel->phase () != Qt::NoScrollPhase && wheel->phase () != Qt::ScrollEnd;
      const Qt::KeyboardModifiers mods = wheel->modifiers ();
      const bool right = m_right_pressed || wheel->buttons () == Qt::RightButton;
      if ((wheel->buttons () != Qt::NoButton && wheel->buttons () != Qt::RightButton) ||
          (mods != Qt::NoModifier && mods != Qt::ShiftModifier && mods != Qt::ControlModifier &&
           ! ((right || m_pan_sequence) && mods == Qt::MetaModifier))) {
        if (! m_scrolling || wheel->phase () == Qt::ScrollBegin) {
          m_pan_sequence = false;
        }
        finish ();
        return false;
      }

#if QT_VERSION >= 0x050e00
      const QPointF pos = wheel->position ();
#else
      const QPointF pos = wheel->posF ();
#endif
      const bool precise = wheel->phase () != Qt::NoScrollPhase ||
                           wheel->source () == Qt::MouseEventSynthesizedBySystem;
      const bool alternate = mp_view->mouse_wheel_mode () != 0;
      if (wheel->phase () == Qt::ScrollBegin || !precise) {
        finish ();
        m_pan_sequence = false;
      }
      // Keep the mode through momentum, when Cocoa no longer reports the
      // right button. A finger scroll can arrive before a button's release.
      // A zero-delta MayBegin can precede a click or a right drag.
      if (right && ! (precise ? wheel->pixelDelta () : wheel->angleDelta ()).isNull ()) {
        m_pan_sequence = true;
        // A scroll may end before the button is released. Its pointer
        // displacement must never be replayed as a drag.
        m_right_action = RightScroll;
      }
      if (right || m_pan_sequence || (alternate && precise && mods == Qt::NoModifier)) {
        apply (m_controls.onPanGesture (precise ? wheel->pixelDelta () : wheel->angleDelta ()));
      } else {
        // wxWidgets 3.2.8 Cocoa window.mm converts precise scrollingDeltaY
        // to int, or multiplies a coarse delta by 10 before truncation.
        // Qt 6.11 qnsview_mouse.mm exports these values at twice the scale
        // in *different* fields. The coarse angle is saturated at +/-120.
        // Use integer division (QPoint / 2 would round) for both signs.
        const int rotation = precise ? wheel->angleDelta ().y () / 2
                                     : wheel->pixelDelta ().y () / 2;
        int speed = 0;
        mp_view->config_get ("kicad-zoom-speed", speed);
        apply (m_controls.onWheel (rotation, pos, canvas->widget ()->size (), mods, alternate, speed),
               wheel->spontaneous ());
      }
      if (! m_scrolling) {
        finish ();
        m_pan_sequence = false;
      }

#if !defined(QT_NO_GESTURES)
    } else if (e->type () == QEvent::NativeGesture) {
      QNativeGestureEvent *gesture = static_cast<QNativeGestureEvent *> (e);
      if (gesture->gestureType () == Qt::ZoomNativeGesture) {
#if QT_VERSION >= 0x60000
        // QWidgetWindow forwards native gestures without localizing them
        // to the target child. Direct widget events already use local units.
        const QPointF p = gesture->spontaneous () ? canvas->widget ()->mapFromGlobal (gesture->globalPosition ())
                                                  : gesture->position ();
#else
        const QPointF p = gesture->localPos ();
#endif
        //  Like wxEVT_MAGNIFY on macOS, native Qt zoom is incremental.
        apply (m_controls.onMagnify (p, gesture->value (), mp_view->mouse_wheel_mode () == 0), gesture->spontaneous ());
#if QT_VERSION >= 0x060200
      } else if (gesture->gestureType () == Qt::PanNativeGesture) {
        apply (m_controls.onPanGesture (gesture->delta ()));
#endif
      } else if (gesture->gestureType () == Qt::BeginNativeGesture || gesture->gestureType () == Qt::EndNativeGesture) {
        m_native_gesture = gesture->gestureType () == Qt::BeginNativeGesture;
        finish ();
      } else {
        return false;
      }
#endif

    } else if (e->type () == QEvent::MouseButtonPress || e->type () == QEvent::MouseButtonDblClick ||
               ((m_chord != NoChord || m_controls.dragging () || m_right_pressed) && (e->type () == QEvent::MouseMove || e->type () == QEvent::MouseButtonRelease))) {
      QMouseEvent *mouse = static_cast<QMouseEvent *> (e);
#if QT_VERSION >= 0x060000
      const QPointF pos = mouse->position ();
#else
      const QPointF pos = mouse->localPos ();
#endif
      const bool down = e->type () == QEvent::MouseButtonPress || e->type () == QEvent::MouseButtonDblClick;
      const bool mixed = (mouse->buttons () & Qt::RightButton) && mouse->buttons () != Qt::RightButton;
      // A second button must not turn a deferred click into two tool
      // clicks. Consume both release orders, including moves in between.
      if (down && ! mixed) {
        m_chord = NoChord; // A fresh press after a missed release.
      } else if (mixed && m_chord == NoChord) {
        if (m_right_pressed || m_controls.dragging ()) {
          m_chord = SuppressChord;
        } else if (down && mouse->button () == Qt::RightButton && (mouse->buttons () & Qt::LeftButton)) {
          // If the left drag already reached a tool, it still needs its
          // release. Never replace that press with the combined mask.
          m_chord = canvas->cancel_pending_click () ? SuppressChord : FinishLeftDrag;
        }
      }
      if (m_chord != NoChord) {
        const bool release_left = m_chord == FinishLeftDrag && e->type () == QEvent::MouseButtonRelease &&
                                  mouse->button () == Qt::LeftButton;
        if (release_left) {
          m_chord = SuppressChord;
        }
        if (mouse->buttons () == Qt::NoButton) {
          m_chord = NoChord;
        }
        m_right_pressed = false;
        m_pan_sequence = false;
        finish ();
        if (release_left) {
          return false;
        }
        if (m_chord == NoChord) {
          canvas->send_mouse_move_event (db::DPoint (pos.x (), pos.y ()), 0);
        }
      } else if (down && mouse->buttons () == Qt::RightButton &&
          (mouse->modifiers () == Qt::NoModifier || mouse->modifiers () == Qt::MetaModifier)) {
        // Defer the tool's right click until release. A pan must never
        // backtrack the in-progress route or open the context menu.
        finish ();
        m_pan_sequence = false;
        m_right_pressed = true;
        m_right_action = PendingClick;
        m_right_origin = pos;
        m_controls.onButton (pos, true);
      } else if (m_right_pressed && e->type () == QEvent::MouseButtonRelease && mouse->button () == Qt::RightButton) {
        m_right_pressed = false;
        track_right_drag (pos);
        if (m_right_action == PendingClick) {
          finish ();
          canvas->send_mouse_press_event (db::DPoint (m_right_origin.x (), m_right_origin.y ()), lay::RightButton);
          return false;
        }
        if (! m_pan_sequence) {
          finish ();
        }
        canvas->send_mouse_move_event (db::DPoint (pos.x (), pos.y ()), 0);
      } else if (m_right_pressed && e->type () == QEvent::MouseMove) {
        if (! (mouse->buttons () & Qt::RightButton)) {
          m_right_pressed = false;
          finish ();
          return false;
        }
        track_right_drag (pos);
      } else if (e->type () == QEvent::MouseMove) {
        if (! (mouse->buttons () & Qt::MiddleButton)) {
          finish ();
          return false;
        }
        apply (m_controls.onMotion (pos));
      } else if (e->type () == QEvent::MouseButtonRelease) {
        if (mouse->button () != Qt::MiddleButton) {
          return false;
        }
        apply (m_controls.onMotion (pos));
        finish ();
        canvas->send_mouse_move_event (db::DPoint (pos.x (), pos.y ()), 0);
      } else {
        finish ();
        if (mouse->buttons () != Qt::MiddleButton || mouse->modifiers () != Qt::NoModifier) {
          return false;
        }
        //  QWidget already captures the mouse until release.
        m_controls.onButton (pos, true);
      }

    } else {
      if (lost_input) {
        m_chord = NoChord;
        m_zoom_escape = false;
        m_right_pressed = false;
        finish ();
      } else if (e->type () == QEvent::KeyPress || e->type () == QEvent::Resize) {
        finish ();
      }
      return false;
    }

    e->accept ();
    return true;
  }

  void apply (const kicad::VIEW_CHANGE &change, bool spontaneous = false)
  {
    if (! (change.factor > 0.0) || (change.factor == 1.0 && change.delta.isNull ())) {
      return;
    }

    //  KLayout's screen Y points up. Compose pan and anchor-preserving
    //  zoom in the unrounded inverse viewport before publishing one change.
    const double factor = 1.0 / change.factor;
    QWidget *w = mp_view->canvas ()->widget ();
    const db::DVector center (w->width () * 0.5, w->height () * 0.5);
    const db::DVector anchor (change.anchor.x (), w->height () - 1 - change.anchor.y ());
    db::DVector shift (change.delta.x (), -change.delta.y ());
    if (change.centerOnCursor) {
      // CenterOnCursor followed by SetScale. Queued Cocoa events still
      // carry the old cursor coordinates for a while after WarpPointer.
      shift += (m_centered ? center : anchor) - center * factor;
    } else {
      shift += anchor * (1.0 - factor);
    }

    //  Accumulate in logical pixels. mouse_event_trans already includes the
    //  display scale and rotation. Re-reading the pixel-rounded viewport at
    //  each pinch update would gradually move the point under the cursor.
    const db::DCplxTrans &screen = mp_view->canvas ()->mouse_event_trans ();
    if (! m_started || ! screen.equal (m_expected)) {
      m_started = false;
      m_screen_to_um = screen.inverted ();
    }
    double mag = m_screen_to_um.mag () * factor;
    if (! (mag > 1e-11 && mag < 1e9)) {
      return;
    }
    if (change.centerOnCursor && !m_centered) {
      m_centered = true;
      const QPoint pos (w->width () / 2, w->height () / 2 - 1);
      mp_view->canvas ()->prepare_mouse_warp (db::DPoint (pos.x (), pos.y ()));
      // Never move the user's pointer in synthetic or offscreen tests.
      if (spontaneous && w->isActiveWindow ()) {
        QCursor::setPos (w->mapToGlobal (pos));
      }
    }
    m_screen_to_um = m_screen_to_um * db::DCplxTrans (factor, 0.0, false, shift);
    if (! m_started || m_last.elapsed () >= 8) {
      flush ();
    } else if (! m_frame.isActive ()) {
      //  Coalesce bursts without delaying a frame that is already due.
      m_frame.start (std::max (1, 8 - int (m_last.elapsed ())));
    }
  }

  void flush ()
  {
    m_frame.stop ();
    if (! mp_view || (m_started && ! mp_view->canvas ()->mouse_event_trans ().equal (m_expected))) {
      //  A different command has changed the viewport in the meantime.
      m_started = false;
      return;
    }

    QWidget *w = mp_view->canvas ()->widget ();
    const db::DBox box = m_screen_to_um * db::DBox (0, 0, w->width (), w->height ());
    if (m_started) {
      //  As with middle-button pan, one gesture is one display history step.
      mp_view->pop_state ();
    }
    m_last.start ();
    if (mp_view->canvas ()->dpr () > 1.0) {
      w->setProperty ("klayoutTrackpadPreview", true);
      m_idle.start (80);
    }
    mp_view->zoom_box (box);
    m_expected = mp_view->canvas ()->mouse_event_trans ();
    m_started = true;
  }

  void restore ()
  {
    if (mp_view) {
      QWidget *w = mp_view->canvas ()->widget ();
      w->setProperty ("klayoutTrackpadPreview", false);
      w->update ();
    }
  }

  void finish ()
  {
    m_controls.onButton (QPointF (), false);
    if (m_frame.isActive ()) {
      flush ();
    }
    if (m_idle.isActive ()) {
      m_idle.stop ();
      restore ();
    }
    m_started = false;
    m_centered = false;
  }
};

}

#endif
