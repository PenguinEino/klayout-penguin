
/*

  KLayout Layout Viewer
  Copyright (C) 2006-2026 Matthias Koefferlein

  This program is free software; you can redistribute it and/or modify
  it under the terms of the GNU General Public License as published by
  the Free Software Foundation; either version 2 of the License, or
  (at your option) any later version.

  This program is distributed in the hope that it will be useful,
  but WITHOUT ANY WARRANTY; without even the implied warranty of
  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
  GNU General Public License for more details.

  You should have received a copy of the GNU General Public License
  along with this program; if not, write to the Free Software
  Foundation, Inc., 51 Franklin St, Fifth Floor, Boston, MA  02110-1301  USA

*/

#include "layMove.h"
#include "layEditable.h"
#include "layLayoutViewBase.h"
#include "layEditorUtils.h"
#include "layEditorOptionsPage.h"
#include "laySelector.h"
#include "laybasicConfig.h"
#include "dbEditGuard.h"

#include <limits>

namespace lay
{

LAYBASIC_PUBLIC std::string move_editor_options_name ("move-editor-options");
LAYBASIC_PUBLIC std::string move_function_name ("move-execute");
LAYBASIC_PUBLIC std::string move_distance_setter_name ("move-distance");

// -------------------------------------------------------------
//  MoveService implementation

class PlacementMoveService : public MoveService
{
public:
  explicit PlacementMoveService (lay::LayoutViewBase *view) : MoveService (view), moved (false), held (false)
  {
    view->cellview_about_to_change_event.add (this, &PlacementMoveService::cell_changing);
    view->cellviews_about_to_change_event.add (this, &PlacementMoveService::invalidate);
    view->active_cellview_changed_event.add (this, &PlacementMoveService::invalidate);
    view->geom_changed_event.add (this, &PlacementMoveService::invalidate);
    view->hier_changed_event.add (this, &PlacementMoveService::invalidate);
  }

  void cell_changing (int) { invalidate (); }
  void edit_cancel () override { invalidate (); }

  void invalidate ()
  {
    if (paste) {
      ui ()->drag_cancel ();
    }
  }

  std::unique_ptr<DeferredPaste> paste;
  db::DPoint start;
  bool moved;
  //  One mouse move arrives several times: for the grab, the active mode and the background.
  //  The last answer stands until the background delivery. An edit ends the paste itself.
  bool placed = false;
  db::DPoint placed_at;
  unsigned int placed_buttons = 0;
  db::DTrans placement;
  //  the drag was started with the button down and ends when it is released
  bool held;
};

DeferredPaste *
MoveService::deferred_paste () const
{
  auto service = m_dragging ? dynamic_cast<const PlacementMoveService *> (this) : 0;
  return service ? service->paste.get () : 0;
}

bool
MoveService::guarded_paste () const
{
  // The transaction is already owned during begin_move, before m_dragging.
  // An unguarded paste has closed its transaction before this point.
  auto manager = mp_view->manager ();
  return deferred_paste () || (mp_transaction && manager && manager->transacting () &&
                               manager->last_transaction_id () == mp_transaction->id ());
}

bool
MoveService::cancel_unprotected_paste ()
{
  if (guarded_paste () && ! db::EditGuard::protection_intact (mp_view->manager ())) {
    mp_view->cancel_edits ();
    mp_editables->clear_selection ();
    return true;
  }
  return false;
}

void
MoveService::start_paste (std::unique_ptr<DeferredPaste> paste, bool transient)
{
  auto service = dynamic_cast<PlacementMoveService *> (this);
  if (! service || m_dragging || paste->bbox ().empty ()) {
    return;
  }
  ui ()->drag_cancel ();
  mp_editables->clear_previous_selection ();
  service->start = drag_origin (paste->bbox ());
  service->moved = false;
  service->placed = false;
  service->paste = std::move (paste);
  set_cursor (lay::Cursor::size_all);
  begin_drag (transient);
}

void
MoveService::read_pointer ()
{
  //  the view may have been zoomed or panned below a resting pointer
  m_mouse_pos = ui ()->mouse_position_um ();
}

void
MoveService::show_at_pointer ()
{
  if (m_dragging) {
    mouse_move_event (m_mouse_pos, 0, false);
  }
}

bool
MoveService::finish_paste (const db::DVector *distance, const db::DCplxTrans *transform)
{
  auto service = dynamic_cast<PlacementMoveService *> (this);
  if (service && service->paste) {
    auto paste = std::move (service->paste);
    bool apply = service->moved || transform || (distance && *distance != db::DVector ());
    bool transient = m_dragging_transient;
    drag_cancel ();
    bool accepted = apply && paste->commit (distance, transform);
    if (transient) {
      mp_editables->clear_selection ();
    }
    return accepted;
  }
  if (transform && guarded_paste ()) {
    if (cancel_unprotected_paste ()) {
      return false;
    }
    // Transform the complete selection before finish_edits drops the
    // rulers and images. End hooks may start their own transaction.
    auto transaction = std::move (mp_transaction);
    auto manager = mp_view->manager ();
    const auto id = transaction->id ();
    const auto count = mp_editables->selection_size ();
    drag_cancel ();
    try {
      if (! count) {
        transaction->cancel ();
      } else {
        for (auto e = mp_editables->begin (); e != mp_editables->end (); ++e) {
          e->transform (*transform);
        }
      }
    } catch (...) {
      transaction->cancel ();
      mp_view->finish_edits ();
      mp_editables->clear_selection ();
      throw;
    }
    transaction.reset ();
    mp_view->finish_edits ();
    const bool accepted = manager->transaction_id_for_undo () == id;
    // A second Apply must not move just the remaining part of the paste.
    if (! accepted || m_dragging_transient || mp_editables->selection_size () != count) {
      mp_editables->clear_selection ();
    }
    return accepted;
  }
  return false;
}

MoveService::MoveService (lay::LayoutViewBase *view)
  : lay::EditorServiceBase (view),
    m_dragging (false),
    m_dragging_transient (false),
    mp_editables (view),
    mp_view (view),
    m_global_grid (0.001)
{ 
  //  .. nothing yet ..
}

MoveService::~MoveService ()
{
  drag_cancel ();
}

void
MoveService::deactivated ()
{
  EditorServiceBase::deactivated ();
  m_shift = db::DPoint ();
  mp_editables->clear_transient_selection ();

  if (m_dragging) {
    //  we don't just call drag_cancel() - this way avoids pending selections with the wrong coordinates
    mp_view->edit_cancel ();
    //  The selections are safe now. A drag that seems to go on would take the next Undo.
    drag_cancel ();
  }
}

bool
MoveService::configure (const std::string &name, const std::string &value)
{
  if (lay::EditorServiceBase::configure (name, value)) {
    return true;
  }

  if (name == cfg_grid) {
    tl::from_string (value, m_global_grid);
  }

  return false;  //  not taken
}

void
MoveService::function (const std::string &name, const std::string &value)
{
  if (name == move_function_name) {

    try {

      db::DVector s;
      tl::from_string (value, s);
      if (deferred_paste ()) {
        finish_paste (&s, 0);
        return;
      }
      if (cancel_unprotected_paste ()) {
        return;
      }

      m_dragging = false;

      show_toolbox (false);
      ui ()->ungrab_mouse (this);

      mp_editables->end_move (s, mp_transaction.release ());

      if (m_dragging_transient) {
        mp_editables->clear_selection ();
      }

      drag_cancel ();

    } catch (...) {
    }

  }
}

bool
MoveService::key_event (unsigned int key, unsigned int buttons)
{
  if (lay::EditorServiceBase::key_event (key, buttons)) {
    return true;
  }

  if (buttons == 0 && (key == lay::KeyEnter || key == lay::KeyReturn)) {
    finish_move ();
    return true;
  }

  double dx = 0.0, dy = 0.0;
  if (int (key) == lay::KeyDown) {
    dy = -1.0;
  } else if (int (key) == lay::KeyUp) {
    dy = 1.0;
  } else if (int (key) == lay::KeyLeft) {
    dx = -1.0;
  } else if (int (key) == lay::KeyRight) {
    dx = 1.0;
  }

  if (! m_dragging && fabs (dx + dy) > 0.0 && mp_editables->has_selection ()) {

    //  determine a shift distance which is 2, 5 or 10 times the grid and is more than 5 pixels
    double dmin = double (5 /*pixels min shift*/) / ui ()->mouse_event_trans ().mag ();
    double d = m_global_grid;
    while (d < dmin) {
      d *= 2.0;
      if (d < dmin) {
        d *= 2.5;
        if (d < dmin) {
          d *= 2.0;
        }
      } 
    }

    db::DVector s = db::DVector (dx * d, dy * d);
    m_shift += s;

    std::string pos = std::string ("dx: ") + tl::micron_to_string (m_shift.x ()) + "  dy: " + tl::micron_to_string (m_shift.y ());
    mp_view->message (pos);

    mp_editables->transform (db::DCplxTrans (s));

    return true;

  } else {
    return false;
  }
}

bool
MoveService::shortcut_override_event (unsigned int key, unsigned int buttons)
{
  if (! m_dragging) {
    if (int (key) == lay::KeyDown ||
        int (key) == lay::KeyLeft ||
        int (key) == lay::KeyUp ||
        int (key) == lay::KeyRight) {
      return true;
    }
  }

  return lay::EditorServiceBase::shortcut_override_event (key, buttons);
}

void
MoveService::show_toolbox (bool visible)
{
  lay::EditorOptionsPage *tb = toolbox_widget ();
  if (tb) {
    tb->set_visible (visible);
  }
}

lay::EditorOptionsPage *
MoveService::toolbox_widget ()
{
  return mp_view->editor_options_pages () ? mp_view->editor_options_pages ()->page_with_name (move_editor_options_name) : 0;
}

bool 
MoveService::mouse_move_event (const db::DPoint &p, unsigned int buttons, bool prio) 
{
  bool ret = false;

  auto held = dynamic_cast<PlacementMoveService *> (this);
  if (m_dragging && held && held->held && (buttons & lay::LeftButton) == 0) {
    //  the release went elsewhere: like the rubber band, give up the drag
    mp_view->cancel_edits ();
  }

  if (m_dragging) {

    set_cursor (lay::Cursor::size_all);
    std::pair<int, db::DTrans> pmv;
    if (auto paste = deferred_paste ()) {
      auto service = static_cast<PlacementMoveService *> (this);
      service->moved = true;
      if (! service->placed || service->placed_at != p || service->placed_buttons != buttons) {
        service->placement = paste->move (service->start, p, ac_from_buttons (buttons), db::DFTrans ());
        service->placed_at = p;
        service->placed_buttons = buttons;
      }
      service->placed = prio;
      pmv = std::make_pair (0, service->placement);
    } else {
      pmv = mp_editables->move (p, ac_from_buttons (buttons));
    }

    //  display the proposed move transformation
    if (pmv.first >= 0) {

      std::string pos = std::string ("dx: ") + tl::micron_to_string (pmv.second.disp ().x ()) + "  dy: " + tl::micron_to_string (pmv.second.disp ().y ());
      if (pmv.second.rot () != 0) {
        pos += std::string ("  ") + ((const db::DFTrans &) pmv.second).to_string ();
      }
      mp_view->message (pos);

      lay::EditorOptionsPage *tb = toolbox_widget ();
      if (tb) {
        tb->configure (move_distance_setter_name, pmv.second.disp ().to_string ());
      }

    }

  } else if (prio) {

    lay::SelectionService *selector = mp_view->selection_service ();
    if (selector) {
      ret = selector->mouse_move_event (p, buttons, prio);
    }

  }

  //  track mouse position for the infix move initiation
  m_mouse_pos = p;

  return ret;  // not taken to allow the mouse tracker to receive events as well
}

bool 
MoveService::mouse_click_event (const db::DPoint &p, unsigned int buttons, bool prio)
{
  if (prio && (buttons & lay::RightButton) != 0 && m_dragging) {
    db::DFTrans rotate ((buttons & lay::ShiftButton) ? db::DFTrans::m90 : db::DFTrans::r90);
    if (auto paste = deferred_paste ()) {
      auto service = static_cast<PlacementMoveService *> (this);
      service->moved = true;
      service->placed = false;
      paste->move (service->start, p, ac_from_buttons (buttons), rotate);
    } else {
      mp_editables->move_transform (p, rotate, ac_from_buttons (buttons));
    }
    return true;
  } 
  if (prio && (buttons & lay::LeftButton) != 0) {
    if (handle_click (p, buttons, false, 0)) {
      return true;
    }
  } 
  if (prio) {
    lay::SelectionService *selector = mp_view->selection_service ();
    if (selector) {
      return selector->mouse_click_event (p, buttons, prio);
    }
  }
  return false;
}

bool 
MoveService::mouse_double_click_event (const db::DPoint &p, unsigned int buttons, bool prio)
{
  if (prio) {

    //  stop dragging if required
    if (m_dragging) {
      handle_click (p, buttons, false, 0);
      if (m_dragging) {
        //  the move was refused and goes on
        return true;
      }
    }

    if (is_active ()) {
      //  in move mode, a double click opens the properties dialog
      lay::SelectionService *selector = mp_view->selection_service ();
      if (selector) {
        return selector->mouse_double_click_event (p, buttons, prio);
      }
    }

  }
  return false;
}

bool 
MoveService::mouse_release_event (const db::DPoint &p, unsigned int buttons, bool prio) 
{ 
  auto service = dynamic_cast<PlacementMoveService *> (this);
  if (prio && m_dragging && service && service->held) {
    if (p != m_mouse_pos) {
      mouse_move_event (p, buttons | lay::LeftButton, prio);
    }
    //  a refused move stays on the pointer and the next click places it
    service->held = false;
    handle_click (p, buttons, false, 0);
    return true;
  }
  if (prio) {
    lay::SelectionService *selector = mp_view->selection_service ();
    if (selector) {
      return selector->mouse_release_event (p, buttons, prio);
    }
  }
  return false;
}

bool 
MoveService::wheel_event (int delta, bool horizontal, const db::DPoint &p, unsigned int buttons, bool prio)
{
  if (prio) {
    lay::SelectionService *selector = mp_view->selection_service ();
    if (selector) {
      return selector->wheel_event (delta, horizontal, p, buttons, prio);
    }
  }
  return false;
}

bool 
MoveService::mouse_press_event (const db::DPoint &p, unsigned int buttons, bool prio)
{
  auto service = dynamic_cast<PlacementMoveService *> (this);
  if (prio && m_dragging && service && service->held) {
    //  another button during the drag
    return true;
  }
  if (prio && (buttons & lay::LeftButton) != 0) {
    if (handle_click (p, buttons, false, 0)) {
      return true;
    }
  } 
  if (prio) {
    lay::SelectionService *selector = mp_view->selection_service ();
    if (selector) {
      return selector->mouse_press_event (p, buttons, prio);
    }
  }
  return false;
}

bool
MoveService::on_selection (const db::DPoint &p)
{
  SelectionProbe *probe = 0;
  for (auto e = mp_editables->begin (); e != mp_editables->end () && ! probe; ++e) {
    probe = dynamic_cast<SelectionProbe *> (&*e);
  }

  for (auto e = mp_editables->begin (); e != mp_editables->end (); ++e) {
    if (! e->has_selection ()) {
      continue;
    }
    bool hit = false;
    if (! probe || ! probe->probe_selection (*e, p, hit)) {
      //  rulers and images: the box alone is too coarse for a slanted ruler
      double l = e->catch_distance ();
      hit = e->selection_bbox ().enlarged (db::DVector (l, l)).contains (p) &&
            e->click_proximity (p, lay::Editable::Reset) < std::numeric_limits<double>::max ();
    }
    if (hit) {
      return true;
    }
  }

  return false;
}

bool
MoveService::start_drag (const db::DPoint &p, unsigned int buttons)
{
  auto service = dynamic_cast<PlacementMoveService *> (this);
  if (! service || m_dragging || ! mp_view->is_editable () ||
      (buttons & (lay::ShiftButton | lay::ControlButton)) != 0) {
    return false;
  }

  std::string enabled;
  bool on = true;
  if (mp_view->config_get (cfg_sel_drag_move, enabled) && ! enabled.empty ()) {
    tl::from_string (enabled, on);
  }
  if (! on || ! on_selection (p) || ! handle_click (p, buttons, false, 0)) {
    return false;
  }

  service->held = true;
  m_mouse_pos = p;
  //  the distance can't be typed with the button down
  show_toolbox (false);
  set_cursor (lay::Cursor::size_all);
  return true;
}

bool
MoveService::start_move (db::Transaction *transaction, bool transient_selection)
{
  if (m_dragging) {
    return false;
  }

  std::unique_ptr<db::Transaction> trans_holder (transaction);

  bool drag_transient = false;

  if (! transaction) {

    //  unless in "continue with move" use case try to establish a selection

    if (! mp_editables->has_selection ()) {
      //  try to use the transient selection for the real one
      mp_editables->transient_to_selection ();
      drag_transient = true;
    }

    if (! mp_editables->has_selection ()) {
      //  still nothing selected
      return false;
    }

  } else {

    //  inherit transient selection mode from previous operation
    drag_transient = transient_selection;

  }

  db::DBox bbox = mp_editables->selection_bbox ();
  if (bbox.empty ()) {
    //  nothing (useful) selected
    return false;
  }

  set_cursor (lay::Cursor::size_all);

  return handle_click (drag_origin (bbox), 0, drag_transient, trans_holder.release ());
}

db::DPoint
MoveService::drag_origin (const db::DBox &bbox) const
{
  //  emulate a "begin move" at the current mouse position if inside the box or the closest point
  //  of the box.

  db::DPoint pstart = m_mouse_pos;
  if (! bbox.contains (pstart)) {
    pstart.set_x (std::max (pstart.x (), bbox.p1 ().x ()));
    pstart.set_x (std::min (pstart.x (), bbox.p2 ().x ()));
    pstart.set_y (std::max (pstart.y (), bbox.p1 ().y ()));
    pstart.set_y (std::min (pstart.y (), bbox.p2 ().y ()));
  }

  return pstart;
}

void
MoveService::begin_drag (bool transient)
{
  ui ()->hover_reset ();
  mp_editables->clear_transient_selection ();
  m_dragging = true;
  m_dragging_transient = transient;
  show_toolbox (true);
  ui ()->grab_mouse (this, false);
  m_shift = db::DPoint ();
}

void
MoveService::finish_move ()
{
  if (m_dragging) {
    handle_click (m_mouse_pos, 0, false, 0);
  }
}

bool 
MoveService::handle_click (const db::DPoint &p, unsigned int buttons, bool drag_transient, db::Transaction *transaction)
{
  std::unique_ptr<db::Transaction> trans_holder (transaction);

  if (! m_dragging) {

    mp_transaction.reset (trans_holder.release ());
    ui ()->drag_cancel ();

    if (mp_editables->begin_move (p, ac_from_buttons (buttons))) {

      begin_drag (drag_transient);
      return true;

    }

  } else {

    if (deferred_paste ()) {
      finish_paste (0, 0);
      return true;
    }
    if (cancel_unprotected_paste ()) {
      return true;
    }

    auto veto = mp_transaction.get () ? lay::Editables::MoveAccepted : mp_editables->veto_move ();
    if (veto == lay::Editables::MoveHeld) {
      return true;
    }

    m_dragging = false;

    show_toolbox (false);
    ui ()->ungrab_mouse (this);

    if (veto == lay::Editables::MoveAccepted) {
      mp_editables->end_move (p, ac_from_buttons (buttons), mp_transaction.release ());
    }

    if (m_dragging_transient) {
      mp_editables->clear_selection ();
    }

    return true;

  }
  return false;
}

void
MoveService::drag_cancel ()
{
  if (auto service = dynamic_cast<PlacementMoveService *> (this)) {
    service->paste.reset ();
    service->held = false;
  }
  if (pending_paste () && mp_view->manager ()->transacting ()) {
    cancel_transaction ();
    mp_editables->clear_selection ();
  }
  m_shift = db::DPoint ();
  if (m_dragging) {

    show_toolbox (false);
    ui ()->ungrab_mouse (this);

    m_dragging = false;

  }
}

void
MoveService::cancel_transaction ()
{ 
  if (m_dragging) {
    if (mp_transaction.get ()) {
      mp_transaction->cancel ();
    }
    mp_transaction.reset (0);
  }
}

void
MoveService::finish_transaction ()
{
  if (m_dragging) {
    mp_transaction.reset (0);
  }
}

// ----------------------------------------------------------------------------

class MoveServiceDeclaration
  : public lay::PluginDeclaration
{
public:
  MoveServiceDeclaration ()
    : lay::PluginDeclaration (-1)
  {
    // .. nothing yet ..
  }

  virtual lay::Plugin *create_plugin (db::Manager * /*manager*/, lay::Dispatcher * /*dispatcher*/, lay::LayoutViewBase *view) const
  {
    return new PlacementMoveService (view);
  }

  virtual std::vector<std::string> additional_editor_options_pages (lay::LayoutViewBase *view) const
  {
    std::vector<std::string> names;
    if (view->is_editable ()) {
      //  TODO: provide in a central place instead of borrowing from the edt module
      names.push_back ("GenericEditorOptions");
    }
    //  TODO: provide in a central place instead of borrowing from the ant module
    names.push_back ("ant::RulerOptions");
    return names;
  }
};

static tl::RegisteredClass<lay::PluginDeclaration> move_service_decl (new MoveServiceDeclaration (), -970, "laybasic::MoveServicePlugin");

}
