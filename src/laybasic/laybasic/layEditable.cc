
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


#include "layEditable.h"
#include "layMove.h"
#include "layLayoutViewBase.h"
#include "dbClipboard.h"
#include "dbEditGuard.h"
#include "tlAssert.h"

#include <algorithm>
#include <memory>

namespace lay
{

// ----------------------------------------------------------------
//  A helper compare functor

template <class X, class Y>
struct first_of_pair_cmp_f 
{
  bool operator() (const std::pair<X,Y> &p1, const std::pair<X,Y> &p2) const
  {
    return p1.first < p2.first;
  }
};

// ----------------------------------------------------------------
//  Editable implementation

Editable::Editable (lay::Editables *editables)
  : mp_editables (editables), m_move_transformation_priority (-1)
{
  if (editables) {
    editables->m_editables.push_back (this);
  }
}

tl::event<const Editable *> &
Editable::selection_invalidated_event ()
{
  // Keep the editable ABI compatible with existing plugins.
  static thread_local tl::event<const Editable *> event;
  return event;
}

void
Editable::init (lay::Editables *editables)
{
  mp_editables = editables;
  if (editables) {
    editables->m_editables.push_back (this);
  }
}

Editable::~Editable ()
{
  //  Reasoning for reset (): on MSVC, virtual functions must not be called inside
  //  the destructor. reset () avoids that lay::Editables::enable calls us.
  reset ();

  //  erase the object from the table of enabled services
  if (mp_editables) {
    mp_editables->enable (this, false);
  }
}

void
Editable::reset_proposed_move_transformation ()
{
  m_move_transformation = db::DTrans ();
  m_move_transformation_priority = -1;
}

void
Editable::propose_move_transformation (const db::DTrans &t, unsigned int priority)
{
  m_move_transformation = t;
  m_move_transformation_priority = priority;
}

// ----------------------------------------------------------------
//  Editables implementation

Editables::Editables (db::Manager *manager)
  : db::Object (manager), m_move_selection (false), m_any_move_operation (false)
{
}

Editables::~Editables ()
{
  cancel_edits ();
}

bool
SelectionPreflight::veto (Editables &editables, Action action, const db::DCplxTrans &tr)
{
  if (editables.manager () && ! editables.manager ()->transacting () && db::EditGuard::attached (editables.manager ())) {
    for (auto e = editables.begin (); e != editables.end (); ++e) {
      SelectionPreflight *check = dynamic_cast<SelectionPreflight *> (&*e);
      if (check && check->veto_selection (editables, action, tr)) {
        return true;
      }
    }
  }
  return false;
}

void
Editables::del (db::Transaction *transaction)
{
  try_del (transaction);
}

bool
Editables::try_del (db::Transaction *transaction)
{
  if (! transaction && SelectionPreflight::veto (*this, SelectionPreflight::Remove)) {
    return false;
  }

  std::unique_ptr<db::Transaction> trans_holder (transaction);

  if (has_selection ()) {

    //  Starting an empty transaction would discard Redo without a guard.
    if (! trans_holder) {
      trans_holder.reset (new db::Transaction (manager (), tl::to_string (tr ("Delete"))));
    }

    try {

      trans_holder->open ();

      //  The begin-edit callback can clear the selection. Do not queue
      //  even the screen update when there is nothing left to remove.
      if (! has_selection ()) {
        return true;
      }

      cancel_edits ();

      //  this dummy operation will update the screen:
      if (manager ()) {
        manager ()->queue (this, new db::Op ());
      }

      for (iterator e = begin (); e != end (); ++e) {
        e->del ();
      }

      signal_selection_changed ();

    } catch (...) {
      trans_holder->cancel ();
      throw;
    }

  }
  return true;
}

void 
Editables::cut ()
{
  if (has_selection ()) {

    cancel_edits ();

    //  this dummy operation will update the screen:
    if (manager ()) {
      manager ()->queue (this, new db::Op ());
    }

    db::Clipboard::instance ().clear ();
    for (iterator e = begin (); e != end (); ++e) {
      e->cut ();
    }

  }
}

void 
Editables::copy ()
{
  if (has_selection ()) {
    db::Clipboard::instance ().clear ();
    for (iterator e = begin (); e != end (); ++e) {
      e->copy ();
    }
  }
}

db::DBox 
Editables::selection_bbox ()
{
  // Selection transforms during a paste use the clipboard's original bounds.
  auto view = dynamic_cast<LayoutViewBase *> (this);
  if (view && view->move_service () && view->move_service ()->deferred_paste ()) {
    return view->move_service ()->deferred_paste ()->bbox ();
  }
  db::DBox sel_bbox;
  for (iterator e = begin (); e != end (); ++e) {
    sel_bbox += e->selection_bbox ();
  }
  return sel_bbox;
}

db::DBox
Editables::selection_catch_bbox ()
{
  db::DBox sel_bbox;
  for (iterator e = begin (); e != end (); ++e) {
    //  we use a larger distance for the bbox because once there is a box it's
    //  more likely we want to capture it and it's tedious to capture a single
    //  text otherwise (issue-994).
    double l = e->catch_distance () * 3.0;
    sel_bbox += e->selection_bbox ().enlarged (db::DVector (l, l));
  }
  return sel_bbox;
}

void
Editables::transform (const db::DCplxTrans &t)
{
  if (SelectionPreflight::veto (*this, SelectionPreflight::Transform, t)) {
    return;
  }

  std::unique_ptr<db::Transaction> trans_holder (new db::Transaction (manager (), tl::to_string (tr ("Transform"))));

  if (has_selection ()) {

    try {

      trans_holder->open ();

      //  this dummy operation will update the screen:
      if (manager ()) {
        manager ()->queue (this, new db::Op ());
      }

      for (iterator e = begin (); e != end (); ++e) {
        e->transform (t);
      }

    } catch (...) {
      trans_holder->cancel ();
      throw;
    }

  }
}

void 
Editables::paste ()
{
  if (! db::Clipboard::instance ().empty ()) {

    cancel_edits ();

    //  this dummy operation will update the screen:
    if (manager () && manager ()->transacting ()) {
      manager ()->queue (this, new db::Op ());
    }

    for (iterator e = begin (); e != end (); ++e) {
      e->paste ();
    }

  }
}

void 
Editables::enable (lay::Editable *obj, bool en)
{
  if (en) {
    m_enabled.insert (obj);
  } else {
    cancel_edits ();
    obj->select (db::DBox (), lay::Editable::Reset);  //  clear selection
    m_enabled.erase (obj);
  }
}

void 
Editables::transient_select (const db::DPoint &pt)
{
  bool same_point = (m_last_selected_point.is_point () && m_last_selected_point.center ().sq_double_distance (pt) < 1e-10);
  if (! same_point) {
    clear_previous_selection ();
  }

  //  in a first pass evaluate the point selection proximity value to select
  //  those plugins that are active. This code is a copy of the code for the single-point selection below.

  std::vector< std::pair <double, iterator> > plugins;

  for (iterator e = begin (); e != end (); ++e) {
    if (m_enabled.find (&*e) != m_enabled.end ()) {
      plugins.push_back (std::make_pair (e->click_proximity (pt, lay::Editable::Replace), e));
    }
  }

  //  sort the plugins found by the proximity
  std::sort (plugins.begin (), plugins.end (), first_of_pair_cmp_f<double, iterator> ());

  //  and call select on those objects until the first one (with the least proximity)
  //  has something selected
  std::vector< std::pair<double, iterator> >::const_iterator pi = plugins.begin (); 
  for ( ; pi != plugins.end (); ++pi) {
    if (pi->second->transient_select (pt)) {
      break;
    }
  }

  //  if no plugin has selected anything, try a reset (clear previous selection) and select again: this is supposed 
  //  to implement the cycling protocol which allows the plugins to cycle through different
  //  selections for repeated clicks on the same point. Let this happen for replace mode 
  //  only because otherwise clearing the selection does not make sense.
  if (same_point && pi == plugins.end ()) {

    clear_previous_selection ();

    plugins.clear ();

    for (iterator e = begin (); e != end (); ++e) {
      if (m_enabled.find (&*e) != m_enabled.end ()) {
        plugins.push_back (std::make_pair (e->click_proximity (pt, lay::Editable::Replace), e));
      }
    }

    //  sort the plugins found by the proximity
    std::sort (plugins.begin (), plugins.end (), first_of_pair_cmp_f<double, iterator> ());

    for (pi = plugins.begin (); pi != plugins.end (); ++pi) {
      if (pi->second->transient_select (pt)) {
        break;
      }
    }

  }

  m_last_selected_point = db::DBox (pt, pt);

  //  send a signal to the observers
  signal_transient_selection_changed ();
}

void 
Editables::clear_previous_selection ()
{
  m_last_selected_point = db::DBox ();
  for (iterator e = begin (); e != end (); ++e) {
    e->clear_previous_selection ();
  }
}

void 
Editables::clear_transient_selection ()
{
  bool had_transient_selection = false;
  for (iterator e = begin (); e != end (); ++e) {
    if (e->has_transient_selection ()) {
      had_transient_selection = true;
    }
    e->clear_transient_selection ();
  }

  //  send a signal to the observers
  if (had_transient_selection) {
    signal_transient_selection_changed ();
  }
}

void
Editables::transient_to_selection ()
{
  bool had_transient_selection = false;
  bool had_selection = false;
  for (iterator e = begin (); e != end (); ++e) {
    if (e->has_selection ()) {
      had_selection = true;
    }
    if (e->has_transient_selection ()) {
      had_transient_selection = true;
    }
    e->select (db::DBox (), lay::Editable::Reset);  //  clear selection
    e->clear_previous_selection ();
    e->transient_to_selection ();
    e->clear_transient_selection ();
  }

  //  send a signal to the observers
  if (had_transient_selection) {
    signal_transient_selection_changed ();
  }
  if (had_selection || had_transient_selection) {
    signal_selection_changed ();
  }
}

void 
Editables::clear_selection ()
{
  cancel_edits ();

  bool had_transient_selection = false;
  bool had_selection = false;

  for (iterator e = begin (); e != end (); ++e) {
    if (e->has_selection ()) {
      had_selection = true;
    }
    if (e->has_transient_selection ()) {
      had_transient_selection = true;
    }
    e->select (db::DBox (), lay::Editable::Reset);  //  clear selection
    e->clear_transient_selection ();
    e->clear_previous_selection ();
  }

  //  send a signal to the observers
  if (had_transient_selection) {
    signal_transient_selection_changed ();
  }
  if (had_selection) {
    signal_selection_changed ();
  }
}

void 
Editables::select (const db::DBox &box, lay::Editable::SelectionMode mode)
{
  if (box.is_point ()) {
    select (box.center (), mode);
  } else {

    cancel_edits ();
    clear_transient_selection ();
    clear_previous_selection ();

    for (iterator e = begin (); e != end (); ++e) {
      if (m_enabled.find (&*e) != m_enabled.end ()) {
        e->select (box, mode); 
      }
    }

    //  send a signal to the observers
    signal_selection_changed ();

  }
}

void 
Editables::select (const db::DPoint &pt, lay::Editable::SelectionMode mode)
{
  bool same_point = (m_last_selected_point.is_point () && m_last_selected_point.center ().sq_double_distance (pt) < 1e-10);
  if (! same_point) {
    clear_previous_selection ();
  }

  cancel_edits ();
  clear_transient_selection ();

  //  in a first pass evaluate the point selection proximity value to select
  //  those plugins that are active.

  std::vector< std::pair <double, iterator> > plugins;

  for (iterator e = begin (); e != end (); ++e) {
    if (m_enabled.find (&*e) != m_enabled.end ()) {
      plugins.push_back (std::make_pair (e->click_proximity (pt, mode), e));
    }
  }

  //  sort the plugins found by the proximity
  std::sort (plugins.begin (), plugins.end (), first_of_pair_cmp_f<double, iterator> ());

  //  and call select on those objects until the first one (with the least proximity)
  //  has something selected
  std::vector< std::pair<double, iterator> >::const_iterator pi = plugins.begin (); 
  for ( ; pi != plugins.end (); ++pi) {
    if (pi->second->select (db::DBox (pt, pt), mode)) {
      break;
    }
  }

  //  if no plugin has selected anything, try a reset (clear_previous selection) and select again: this is supposed 
  //  to implement the cycling protocol which allows the plugins to cycle through different
  //  selections for repeated clicks on the same point. Let this happen for replace mode 
  //  only because otherwise clearing the selection does not make sense.
  if (same_point && pi == plugins.end () && mode == lay::Editable::Replace) {

    clear_previous_selection ();

    plugins.clear ();

    for (iterator e = begin (); e != end (); ++e) {
      if (m_enabled.find (&*e) != m_enabled.end ()) {
        plugins.push_back (std::make_pair (e->click_proximity (pt, mode), e));
      }
    }

    std::sort (plugins.begin (), plugins.end (), first_of_pair_cmp_f<double, iterator> ());

    for (pi = plugins.begin (); pi != plugins.end (); ++pi) {
      if (pi->second->select (db::DBox (pt, pt), mode)) {
        break;
      }
    }

  }

  //  in replace mode clear the selections on the following plugins
  if (mode == lay::Editable::Replace && pi != plugins.end ()) {
    for (++pi ; pi != plugins.end (); ++pi) {
      pi->second->select (db::DBox (), lay::Editable::Reset);
    }
  }

  m_last_selected_point = db::DBox (pt, pt);

  //  send a signal to the observers
  signal_selection_changed ();
}

void
Editables::repeat_selection (Editable::SelectionMode mode)
{
  if (m_last_selected_point.is_point ()) {
    select (m_last_selected_point, mode);
  }
}

bool 
Editables::begin_move (const db::DPoint &p, lay::angle_constraint_type ac)
{
  cancel_edits ();
  clear_previous_selection ();

  m_move_start = p;
  m_move_transform = db::DFTrans ();

  m_move_selection = false;
  m_any_move_operation = false;

  // A paste always moves the entire clipboard, even if the pointer is
  // over a ruler endpoint or an image handle that could take a partial move.
  auto view = dynamic_cast<LayoutViewBase *> (this);
  if (view && view->move_service () && view->move_service ()->guarded_paste ()) {
    for (iterator e = begin (); e != end (); ++e) {
      e->begin_move (Editable::Selected, p, ac);
    }
    return true;
  }

  //  In a first pass evaluate the point selection proximity value to select
  //  those plugins that are close to the given point. This code is a copy of the code for the single-point selection below.
  std::vector< std::pair <double, iterator> > plugins;

  for (iterator e = begin (); e != end (); ++e) {
    if (m_enabled.find (&*e) != m_enabled.end ()) {
      plugins.push_back (std::make_pair (e->click_proximity (p, lay::Editable::Replace), e));
    }
  }

  //  sort the plugins found by the proximity
  std::sort (plugins.begin (), plugins.end (), first_of_pair_cmp_f<double, iterator> ());

  if (has_selection () && selection_catch_bbox ().contains (p)) {

    //  if anything is selected and we are within the selection bbox, 
    //  issue a move operation on all editables: first try a Partial mode begin_move
    for (std::vector< std::pair<double, iterator> >::const_iterator pi = plugins.begin (); pi != plugins.end (); ++pi) {

      if (pi->second->begin_move (Editable::Partial, p, ac)) {

        //  clear the selection on all other plugins, because we focus on one plugin
        for (std::vector< std::pair<double, iterator> >::const_iterator pii = plugins.begin (); pii != plugins.end (); ++pii) {
          if (pii->second != pi->second) {
            pii->second->select (db::DBox (), lay::Editable::Reset);
          }
        }

        return true;

      }

    }

    //  if something is selected, issue a move operation on all editables
    for (iterator e = begin (); e != end (); ++e) {
      e->begin_move (Editable::Selected, p, ac);
    }

    return true;

  } else {

    //  don't move the selection - clear the existing one first
    clear_selection ();

    //  if nothing is selected, issue a move operation on all editables
    std::vector< std::pair<double, iterator> >::const_iterator pi = plugins.begin ();
    //  HACK: only the first plugin (measured through click_proximity) has a chance to intercept
    //  the standard procedure which is select + move selected. The reason behind that is that
    //  for example edtService does not implement Any but rather relies on select + Selected mode.
    //  Hence allowing some "later" plugin to override it at this point would break the least
    //  proximity priority rule.
    if (pi != plugins.end () && pi->second->begin_move (Editable::Any, p, ac)) {
      return true;
    }

    //  nothing particular selected - select ourselves and start over
    select (p, Editable::Replace);

    //  now we assume we have a selection - try to begin_move on this.
    if (has_selection ()) {
      m_move_selection = true;
      for (iterator e = begin (); e != end (); ++e) {
        e->begin_move (Editable::Selected, p, ac);
      }
      return true;
    } else {
      return false;
    }

  }
}

std::pair<int, db::DTrans>
Editables::move (const db::DPoint &p, lay::angle_constraint_type ac)
{
  int move_transformation_priority = -1;
  db::DTrans move_transformation (p - m_move_start);
  move_transformation *= db::DTrans (m_move_transform);

  m_any_move_operation = true;

  for (iterator e = begin (); e != end (); ++e) {

    e->reset_proposed_move_transformation ();

    e->move (p, ac);

    auto pmv = e->proposed_move_transformation ();
    if (move_transformation_priority < 0 || (pmv.first >= 0 && pmv.first <= move_transformation_priority)) {
      move_transformation_priority = pmv.first;
      move_transformation = pmv.second;
    }

  }

  return std::make_pair (move_transformation_priority, move_transformation);
}

void 
Editables::move_transform (const db::DPoint &p, db::DFTrans t, lay::angle_constraint_type ac)
{
  m_any_move_operation = true;
  m_move_transform *= t;

  for (iterator e = begin (); e != end (); ++e) {
    e->move_transform (p, t, ac);
  }

  //  Snap once more now that all parts of the selection have the new orientation.
  for (iterator e = begin (); e != end (); ++e) {
    e->move (p, ac);
  }
}

void
Editables::end_move (const db::DVector &v, db::Transaction *transaction)
{
  if (! transaction && (m_any_move_operation || v != db::DVector ()) &&
      SelectionPreflight::veto (*this, SelectionPreflight::MoveBy, db::DCplxTrans (v))) {
    edit_cancel ();
    if (m_move_selection) {
      clear_selection ();
    }
    return;
  }

  std::unique_ptr<db::Transaction> trans_holder (transaction ? transaction : new db::Transaction (manager (), tl::to_string (tr ("Move"))));

  if (m_any_move_operation || v != db::DVector ()) {

    trans_holder->open ();

    //  this dummy operation will update the screen:
    if (manager ()) {
      manager ()->queue (this, new db::Op ());
    }

    for (iterator e = begin (); e != end (); ++e) {
      e->end_move (v);
    }

    //  clear the selection that was set previously
    if (m_move_selection) {
      clear_selection ();
    }

  } else {

    trans_holder->cancel ();
    edit_cancel ();

  }
}

Editables::MoveVeto
Editables::veto_move ()
{
  // A cancelled transform can reorder shapes even after undo. Give a guarded
  // point move a chance to stop before even constructing the transaction.
  if (m_any_move_operation && manager () && ! manager ()->transacting () && db::EditGuard::attached (manager ())) {
    for (iterator e = begin (); e != end (); ++e) {
      MovePreflight *preflight = dynamic_cast<MovePreflight *> (&*e);
      if (preflight && preflight->veto_move (*this)) {
        if (preflight->holds_move ()) {
          return MoveHeld;
        }
        edit_cancel ();
        if (m_move_selection) {
          clear_selection ();
        }
        return MoveCancelled;
      }
    }
  }
  return MoveAccepted;
}

void
Editables::end_move (const db::DPoint &p, lay::angle_constraint_type ac, db::Transaction *transaction)
{
  std::unique_ptr<db::Transaction> trans_holder (transaction ? transaction : new db::Transaction (manager (), tl::to_string (tr ("Move"))));

  if (m_any_move_operation) {

    trans_holder->open ();

    //  this dummy operation will update the screen:
    if (manager ()) {
      manager ()->queue (this, new db::Op ());
    }

    for (iterator e = begin (); e != end (); ++e) {
      e->end_move (p, ac);
    }

    //  clear the selection that was set previously
    if (m_move_selection) {
      clear_selection ();
    }

  } else {

    trans_holder->cancel ();

    //  if nothing was moved, treat the end_move as a select which makes the move sticky or
    //  replaces a complex selection by a simple one
    edit_cancel ();
    select (p, Editable::Replace);

  }
}

size_t 
Editables::selection_size ()
{
  size_t c = 0;
  for (iterator e = begin (); e != end (); ++e) {
    c += e->selection_size ();
  }
  return c;
}

bool
Editables::has_selection ()
{
  for (iterator e = begin (); e != end (); ++e) {
    if (e->has_selection ()) {
      return true;
    }
  }
  return false;
}

void
Editables::edit_cancel ()
{
  clear_previous_selection ();
  for (iterator e = begin (); e != end (); ++e) {
    e->edit_cancel ();
  }
}

void
Editables::edit_finish ()
{
  clear_previous_selection ();
  for (iterator e = begin (); e != end (); ++e) {
    e->edit_finish ();
  }
}

void
Editables::cancel_edits ()
{
  for (iterator e = begin (); e != end (); ++e) {
    e->edit_cancel ();
  }
}

void
Editables::finish_edits ()
{
  for (iterator e = begin (); e != end (); ++e) {
    e->edit_finish ();
  }
}

void
Editables::show_properties ()
{
  //  The default implementation does nothing
}

}

