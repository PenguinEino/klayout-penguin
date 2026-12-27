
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

#include "layLayoutViewBase.h"
#include "edtMoveTrackerService.h"
#include "edtService.h"
#include "edtPartialService.h"
#include "dbEditGuard.h"

#include <algorithm>
#include <list>
#include <map>
#include <set>

namespace edt
{

// -------------------------------------------------------------

MoveTrackerService::MoveTrackerService (lay::LayoutViewBase *view)
  : lay::EditorServiceBase (view),
    mp_view (view), m_holding (false)
{ 
  view->canvas ()->layers_hidden_event.add (this, &MoveTrackerService::layers_hidden);
  view->layer_list_changed_event.add (this, &MoveTrackerService::layer_list_changed);
  view->current_layer_list_changed_event.add (this, &MoveTrackerService::layer_tab_changed);
}

MoveTrackerService::~MoveTrackerService ()
{
  //  .. nothing yet ..
}

void
MoveTrackerService::layer_list_changed (int flags)
{
  if ((flags & 3) != 0) {
    layers_hidden ();
  }
}

void
MoveTrackerService::layer_tab_changed (int)
{
  layers_hidden ();
}

void
MoveTrackerService::layers_hidden ()
{
  // The panel can hide a group and show some of its layers in one
  // transaction. Do not inspect a partial tree or notify selection
  // listeners until the complete change has been committed. During
  // rollback even a still-selected object can be halfway through removal.
  if (view ()->transacting ()) {
    return;
  }
  if (view ()->replaying ()) {
    // A direct Manager undo or redo need not clear the hover. Recheck
    // only the final mask, even when many layers change in a single step.
    if (auto after = db::EditGuard::history_applied_event (view ()->manager ())) {
      after->add (this, &MoveTrackerService::layers_hidden);
    }
    return;
  }

  // Keep the same selection criteria as ShapeFinder and InstFinder. A
  // collapsed instance is still displayed as a cell box without any layers.
  std::map<unsigned int, std::vector<int> > layers;
  auto hidden = [&] (const lay::ObjectInstPath &path) {
    const unsigned int index = path.cv_index ();
    const auto &cv = view ()->cellview (index);
    if (! cv.is_valid () || ! path.is_valid (view ())) {
      return false;  // A layout change owns invalidation of the old selection.
    }
    const auto &layout = cv->layout ();
    if (! layers.count (index)) {
      auto &shown = layers[index];
      shown = view ()->visible_layer_indices (index);
      shown.push_back (layout.error_layer ());
      if (view ()->guiding_shapes_visible ()) {
        shown.push_back (layout.guiding_shape_layer ());
      }
    }
    const auto &shown = layers[index];
    if (! path.is_cell_inst ()) {
      return std::find (shown.begin (), shown.end (), int (path.layer ())) == shown.end ();
    }
    const auto &cell = layout.cell (path.cell_index_tot ());
    int depth = int (cv.specific_path ().size () + std::distance (path.begin (), path.end ()));
    return depth < view ()->get_max_hier_levels () && ! view ()->is_cell_hidden (cell.cell_index (), index) &&
           ! cell.bbox ().empty () && std::none_of (shown.begin (), shown.end (), [&] (int l) { return ! cell.bbox (l).empty (); });
  };

  // A transformation or an edge selection must stay together or be
  // cancelled as a whole. Never change the membership of a live drag.
  for (auto svc : view ()->get_plugins<PartialService> ()) {
    for (const auto &entry : svc->m_selection) {
      if (hidden (entry.first)) {
        view ()->clear_selection ();
        return;
      }
    }
  }
  bool changed = false, clear_hover = false;
  std::vector<lay::ObjectInstPath> selected;
  for (auto svc : view ()->get_plugins<Service> ()) {
    // Cut can promote the hover to a selection without another mouse
    // event. Preserve a still-visible hover, just like a real selection.
    const auto &hover = svc->transient_selection ();
    clear_hover = clear_hover || std::any_of (hover.begin (), hover.end (), hidden);
    if (! svc->has_selection ()) {
      continue;
    }
    selected.clear ();
    svc->get_selection (selected);
    auto keep = std::remove_if (selected.begin (), selected.end (), hidden);
    if (keep != selected.end ()) {
      if (view ()->move_service () && view ()->move_service ()->dragging ()) {
        view ()->clear_selection ();
        return;
      }
      svc->set_selection (selected.begin (), keep);
      changed = true;
    }
  }
  if (clear_hover) {
    view ()->clear_transient_selection ();
  }
  if (changed) {
    view ()->signal_selection_changed ();
  }
}

bool  
MoveTrackerService::begin_move (lay::Editable::MoveMode mode, const db::DPoint & /*p*/, lay::angle_constraint_type /*ac*/)
{
  if (view ()->is_editable () && mode == lay::Editable::Selected) {
    m_holding = false;
    open_editor_hooks ();
  }
  return false;
}

bool
MoveTrackerService::preflight (lay::Editables &editables)
{
  return preflight (editables, lay::SelectionPreflight::PointMove, db::DCplxTrans ());
}

bool
MoveTrackerService::preflight (lay::Editables &editables, lay::SelectionPreflight::Action action, const db::DCplxTrans &tr)
{
  // Unlike the hover protocol, a failed callback must stop the batch. Never
  // ask for a verdict on a partial delivery or on a previous mouse position.
  try {
    if (action == lay::SelectionPreflight::PointMove) {
      // A click without a motion after the last veto
      resume_move ();
    }
    return check_final_move (editables, action, tr);
  } catch (tl::CancelException &) {
    return false;
  } catch (tl::Exception &ex) {
    tl::error << ex.msg ();
  } catch (std::exception &ex) {
    tl::error << ex.what ();
  }
  return false;
}

static bool
check_paste_bindings (lay::LayoutViewBase *view, unsigned int index, tl::weak_collection<EditorHooks> &hooks)
{
  auto &clip = db::Clipboard::instance ();
  bool hierarchy = false;
  for (auto c = clip.begin (); c != clip.end (); ++c) {
    if (! dynamic_cast<const SelectionClipboard *> (*c)) {
      return false;
    }
    hierarchy |= ! dynamic_cast<const DirectShapeClipboard *> (*c);
  }
  if (! hierarchy) {
    return false;
  }

  const auto &cv = view->cellview (index);
  const auto &layout = cv->layout ();
  const auto &cell = layout.cell (cv.cell_index ());
  if (cell.is_proxy () || ! view->manager ()->is_enabled () || view->manager ()->replaying ()) {
    return false;
  }
  // ClipboardData skips recursive instances. Leave uncertain or proxy
  // ancestry to transaction validation instead of predicting recovery.
  std::set<db::cell_index_type> callers;
  cell.collect_caller_cells (callers);
  callers.insert (cv.cell_index ());
  for (auto caller : callers) {
    if (layout.cell (caller).is_proxy ()) {
      return false;
    }
  }

  std::map<db::LayerProperties, int, db::LPLogicalLessFunc> destinations;
  for (unsigned int l = 0; l < layout.layers (); ++l) {
    if (layout.is_valid_layer (l)) {
      destinations.emplace (layout.get_properties (l), l);
    }
  }
  std::vector<int> layers;
  std::vector<db::properties_id_type> ids;
  for (auto c = clip.begin (); c != clip.end (); ++c) {
    auto data = static_cast<const SelectionClipboard *> (*c);
    layers.insert (layers.end (), data->deep_instances.size (), -1);
    ids.insert (ids.end (), data->deep_instances.begin (), data->deep_instances.end ());
    for (const auto &item : data->references) {
      auto target = layout.cell_by_name (item.first.c_str ());
      if (! target.first || ! callers.count (target.second)) {
        layers.push_back (-1);
        ids.push_back (item.second);
      }
    }
    for (const auto &entry : data->shapes) {
      auto dest = destinations.find (entry.first);
      if (dest != destinations.end ()) {
        layers.insert (layers.end (), entry.second.size (), dest->second);
        ids.insert (ids.end (), entry.second.begin (), entry.second.end ());
      }
    }
  }
  if (! ids.empty ()) {
    auto ref = view->cellview_ref (index);
    for (auto h = hooks.begin (); h != hooks.end (); ++h) {
      tl::shared_ptr<EditorHooks> hook (h.operator-> ());
      if (request_binding_veto (hook.get (), ref, layers, ids)) {
        return true;
      }
    }
  }
  return false;
}

bool
MoveTrackerService::check_final_move (lay::Editables &editables, lay::SelectionPreflight::Action action, const db::DCplxTrans &tr)
{
  typedef lay::SelectionPreflight Command;
  const bool standalone = action == Command::Transform || action == Command::Remove || action == Command::Paste;
  if (view ()->active_cellview_index () < 0 || ! view ()->is_editable () || (standalone && ! m_editor_hooks.empty ())) {
    return false;
  }
  const unsigned int index = (unsigned int) view ()->active_cellview_index ();
  const lay::CellView &cv = view ()->cellview (index);
  if (! cv.is_valid () ||
      (! cv.specific_path ().empty () && (action == Command::Remove || action == Command::Paste))) {
    return false;
  }

  // A menu command has no open editor session. Only the hooks requesting
  // this particular veto should see a temporary session.
  tl::weak_collection<EditorHooks> local;
  if (standalone) {
    auto technology = cv->layout ().technology ();
    local = EditorHooks::get_editor_hooks (technology ? technology->name () : std::string ());
  }
  if (action == Command::Paste) {
    return check_paste_bindings (view (), index, local);
  }
  auto &hooks = standalone ? local : m_editor_hooks;
  auto wanted = action == Command::Remove ? wants_delete_veto : wants_move_veto;
  auto first = hooks.begin ();
  while (first != hooks.end () && ! wanted (first.operator-> ())) {
    ++first;
  }
  if (first == hooks.end ()) {
    return false;
  }

  // A wire and a bound instance use separate services. Only combine whole
  // selections with exactly the same final transformation. Partial edits
  // and tools such as rulers cannot contribute to such a batch.
  Service *whole = 0;
  PartialService *partial = 0;
  std::vector<lay::ObjectInstPath> objects;
  for (auto e = editables.begin (); e != editables.end (); ++e) {
    if (! e->has_selection ()) {
      continue;
    }
    if (auto svc = dynamic_cast<Service *> (&*e)) {
      if (partial || svc->is_moving () == standalone ||
          (action == Command::PointMove && svc->move_trans () == db::DTrans ()) ||
          (! standalone && whole && svc->move_trans () != whole->move_trans ())) {
        return false;
      }
      std::vector<lay::ObjectInstPath> batch;
      svc->get_selection (batch);
      if (batch.empty () || batch.size () != svc->selection_size ()) {
        return false;
      }
      objects.insert (objects.end (), batch.begin (), batch.end ());
      whole = svc;
    } else if (auto svc = dynamic_cast<PartialService *> (&*e)) {
      if (action != Command::PointMove || whole || partial || ! svc->m_moving || svc->m_current == svc->m_start) {
        return false;
      }
      for (const auto &entry : svc->m_selection) {
        objects.push_back (entry.first);
      }
      partial = svc;
    } else {
      return false;
    }
  }

  if (objects.empty ()) {
    return false;
  }

  db::DCplxTrans transform (tr);
  if (whole && action == Command::MoveBy) {
    // Service::end_move(vector) replaces the live displacement and keeps
    // the rotation and mirror. The last pointer position is not the target.
    transform = db::DCplxTrans (db::DTrans (tr.disp ()) * db::DTrans (whole->move_trans ().fp_trans ()));
  } else if (whole && action == Command::PointMove) {
    transform = db::DCplxTrans (whole->move_trans ());
  }

  // Point end_move consumes the corrected native state, not release coordinates.
  // For a direct instance the final path element is the object, not part of
  // its parent transform. Repeated paths and array elements are ambiguous.
  lay::TransformationVariants tv (view ());
  std::set<db::Shape> shapes;
  std::set<db::Instance> instances;
  std::list<db::Shapes> scratch;
  std::vector<db::CplxTrans> views;
  std::vector<db::ICplxTrans> transforms;
  std::vector<db::Shape> modified;
  for (const auto &obj : objects) {
    if (obj.cv_index () != index || obj.topcell () != cv.cell_index () || ! obj.is_valid (view ())) {
      return false;
    }
    if (! obj.is_cell_inst () && (! cv->layout ().is_valid_layer (obj.layer ()) || obj.layer () == cv->layout ().guiding_shape_layer ())) {
      return false;
    }
    // A Select All deletion can include child paths and multiple references
    // to the same record. Forward the complete selection without flattening
    // or inferring which descendants the removal would affect.
    if (action == Command::Remove) {
      continue;
    }
    // Only extend preflight into the hierarchy for a guarded editor.
    if ((! cv.specific_path ().empty () || (! obj.is_cell_inst () && obj.begin () != obj.end ())) &&
        ! db::EditGuard::attached (view ()->manager ())) {
      return false;
    }
    if (obj.is_cell_inst ()) {
      if (partial || ! cv.specific_path ().empty () || std::distance (obj.begin (), obj.end ()) != 1 ||
          obj.back ().inst_ptr.cell_inst ().size () != 1 || ! instances.insert (obj.back ().inst_ptr).second) {
        return false;
      }
    } else if (! shapes.insert (obj.shape ()).second) {
      return false;
    }
    auto variants = obj.is_cell_inst () ? tv.per_cv (index) : tv.per_cv_and_layer (index, obj.layer ());
    if (! variants || variants->size () != 1) {
      return false;
    }
    db::CplxTrans tt = variants->front () * db::CplxTrans (cv->layout ().dbu ()) * cv.context_trans ();
    // Match Service::transform's two conjugations and round only in
    // the shape's owning cell. A direct instance has no parent path.
    db::CplxTrans path (obj.trans ());
    views.push_back (tt * path);
    if (whole) {
      db::DCplxTrans local (tt.inverted () * transform * tt);
      transforms.push_back (db::ICplxTrans (path.inverted () * local * path));
    } else {
      // Use the commit routine on disposable shapes, including compressed
      // paths, projected edges and any selected vertices of the same object.
      std::map<EdgeWithIndex, db::Edge> edges;
      std::map<PointWithIndex, db::Point> points;
      // Independent containers keep earlier handles valid across insertions.
      scratch.emplace_back ();
      modified.push_back (partial->modify_shape (tv, scratch.back ().insert (obj.shape ()), obj, partial->m_selection.at (obj),
                                                db::DTrans (partial->m_current - partial->m_start), edges, points));
    }
  }

  for (auto h = first; h != hooks.end (); ++h) {
    if (! wanted (h.operator-> ())) {
      continue;
    }
    tl::shared_ptr<EditorHooks> hook (h.operator-> ());
    bool veto = false;
    try {
      if (standalone) {
        lay::CellViewRef cv_ref (view ()->cellview_ref (index));
        hook->begin_edit (cv_ref);
      }
      if (action == Command::Remove) {
        veto = request_delete_veto (hook.operator-> (), objects);
      } else {
        hook->begin_edits ();
        for (size_t i = 0; i < objects.size (); ++i) {
          if (whole) {
            hook->transformed (objects[i], transforms[i], views[i]);
          } else {
            hook->modified (objects[i], modified[i], views[i]);
          }
        }
        hook->end_edits ();
        veto = request_move_veto (hook.operator-> (), whole ? "move" : "partial");
      }
    } catch (...) {
      if (standalone) {
        hook->end_edit ();
      }
      throw;
    }
    if (standalone) {
      hook->end_edit ();
    }
    if (veto) {
      if (whole && action == Command::PointMove) {
        // End this session, so the hooks can report the reason. The next
        // motion opens a new one for the same objects.
        move_cancel ();
        m_holding = true;
      }
      return true;
    }
  }
  return false;
}

void
MoveTrackerService::resume_move ()
{
  if (m_holding) {
    m_holding = false;
    open_editor_hooks ();
  }
}

// Only accept a correction if both the proposal and the result are on
// the native grid. The same contract applies before and after preview.
template <class Request>
static bool
snap_translation (const db::DVector &displacement, const db::DVector &grid, db::DTrans &corrected, Request request)
{
  db::DPoint target = db::DPoint () + displacement;
  if (grid.x () <= 0.0 || grid.y () <= 0.0 || ! lay::snap_xy (target, grid).equal (target)) {
    return false;
  }

  db::DVector delta = request (target, grid);
  db::DPoint snapped = lay::snap_xy (target + delta, grid);
  if (delta == db::DVector () || ! snapped.equal (target + delta)) {
    return false;
  }

  corrected = db::DTrans (snapped - db::DPoint ());
  return true;
}

void
MoveTrackerService::issue_edit_events (bool adjust)
{
  if (m_editor_hooks.empty ()) {
    return;
  }

  call_editor_hooks (m_editor_hooks, &edt::EditorHooks::begin_edits);

  //  build the transformation variants cache
  lay::TransformationVariants tv (view ());

  std::vector<edt::Service *> services = view ()->get_plugins<edt::Service> ();
  std::vector<lay::ObjectInstPath> sel;

  for (auto s = services.begin (); s != services.end (); ++s) {

    edt::Service *svc = *s;

    sel.clear ();
    svc->get_selection (sel);

    for (auto r = sel.begin (); r != sel.end (); ++r) {

      const lay::CellView &cv = view ()->cellview (r->cv_index ());

      //  compute the transformation into context cell's micron space
      double dbu = cv->layout ().dbu ();
      db::CplxTrans gt = db::CplxTrans (dbu) * cv.context_trans () * r->trans ();

      //  get one representative global transformation
      const std::vector<db::DCplxTrans> *tv_list = 0;
      if (r->is_cell_inst ()) {
        tv_list = tv.per_cv (r->cv_index ());
      } else {
        tv_list = tv.per_cv_and_layer (r->cv_index (), r->layer ());
      }
      if (tv_list && ! tv_list->empty ()) {
        gt = tv_list->front () * gt;
      }

      // A single device needs no layout trial at the unsnapped position.
      // Only opt in for one hook: other observers expect both reports.
      // The final preflight still builds its own batch before mutation.
      if (adjust && r->is_cell_inst () && sel.size () == 1 && m_editor_hooks.size () == 1 &&
          svc->is_moving () && svc->move_trans ().rot () == 0 && view ()->selection_size () == 1 &&
          ! view ()->transacting () && db::EditGuard::attached (view ()->manager ()) &&
          r->cv_index () == view ()->active_cellview_index () && cv.specific_path ().empty () &&
          std::distance (r->begin (), r->end ()) == 1 && r->back ().inst_ptr.cell_inst ().size () == 1 &&
          tv_list && tv_list->size () == 1 && gt == db::CplxTrans (dbu)) {
        db::DTrans corrected;
        auto request = [&] (const db::DPoint &target, const db::DVector &grid) {
          return edt::constrain_instance (m_editor_hooks, r->back ().inst_ptr, target, grid, gt, true /*moving*/);
        };
        if (snap_translation (svc->move_trans ().disp (), svc->edit_grid (), corrected, request)) {
          svc->move_markers (corrected);
          propose_move_transformation (corrected, 0);
          adjust = false;
        }
      }

      //  compute the move transformation in local object space
      db::ICplxTrans applied = gt.inverted () * db::DCplxTrans (svc->move_trans ()) * gt;

      call_editor_hooks<const lay::ObjectInstPath &, const db::ICplxTrans &, const db::CplxTrans &> (m_editor_hooks, &edt::EditorHooks::transformed, *r, applied, gt);

    }

  }

  //  make the Partial Edit Service issue "modify" events

  std::vector<edt::PartialService *> partial_services = view ()->get_plugins<edt::PartialService> ();

  for (auto s = partial_services.begin (); s != partial_services.end (); ++s) {
    (*s)->issue_editor_hook_calls (m_editor_hooks);
  }

  call_editor_hooks (m_editor_hooks, &edt::EditorHooks::end_edits);

  if (! adjust || ! db::EditGuard::attached (view ()->manager ())) {
    return;
  }

  //  Only correct one common translation. Never split a selection across
  //  different grids, transform variants or Move and Partial services.
  edt::Service *whole = 0;
  edt::PartialService *partial = 0;
  for (auto svc : services) {
    if (svc->is_moving () && svc->has_selection ()) {
      if (svc->move_trans ().rot () != 0 ||
          (whole && (svc->move_trans () != whole->move_trans () || svc->edit_grid () != whole->edit_grid ()))) {
        return;
      }
      whole = svc;
    }
  }
  for (auto svc : partial_services) {
    if (svc->m_moving && svc->has_selection ()) {
      if (whole || partial) {
        return;
      }
      partial = svc;
    }
  }
  if (! whole && ! partial) {
    return;
  }

  auto request = [&] (const db::DPoint &target, const db::DVector &grid) {
    return edt::constrain (m_editor_hooks, whole ? "move" : "partial", target, grid, db::Shape (), db::CplxTrans ());
  };
  db::DVector displacement = whole ? whole->move_trans ().disp () : partial->m_current - partial->m_start;
  db::DVector grid = whole ? whole->edit_grid () : (partial->m_edit_grid == db::DVector () ? partial->m_global_grid : partial->m_edit_grid);
  db::DTrans corrected;
  if (! snap_translation (displacement, grid, corrected, request)) {
    return;
  }

  if (whole) {
    for (auto svc : services) {
      if (svc->is_moving () && svc->has_selection ()) {
        svc->move_markers (corrected);
      }
    }
  } else {
    partial->m_current = partial->m_start + corrected.disp ();
    partial->clear_mouse_cursors ();
    partial->selection_to_view ();
  }
  //  Report the displacement used by end_move and refresh the callbacks
  //  with the exact native geometry (including Partial edge projections).
  propose_move_transformation (corrected, 0);
  issue_edit_events ();
}

void  
MoveTrackerService::move (const db::DPoint & /*pu*/, lay::angle_constraint_type /*ac*/)
{
  resume_move ();
  issue_edit_events (true);
}

void  
MoveTrackerService::move_transform (const db::DPoint & /*pu*/, db::DFTrans /*tr*/, lay::angle_constraint_type /*ac*/)
{
  //  we don't interpret this event, but use it to request status from the editor services
  resume_move ();
  issue_edit_events ();
}

void  
MoveTrackerService::end_move (const db::DPoint & /*p*/, lay::angle_constraint_type /*ac*/)
{
  call_editor_hooks (m_editor_hooks, &edt::EditorHooks::commit_edit);
  move_cancel (); // formally this functionality fits here
}

void
MoveTrackerService::end_move (const db::DVector & /*v*/)
{
  call_editor_hooks (m_editor_hooks, &edt::EditorHooks::commit_edit);
  move_cancel (); // formally this functionality fits here
}

void
MoveTrackerService::edit_cancel ()
{
  move_cancel ();
}

void
MoveTrackerService::move_cancel ()
{
  m_holding = false;
  call_editor_hooks (m_editor_hooks, &edt::EditorHooks::end_edit);
  m_editor_hooks.clear ();
}

void
MoveTrackerService::open_editor_hooks ()
{
  lay::CellViewRef cv_ref (view ()->cellview_ref (view ()->active_cellview_index ()));
  if (! cv_ref.is_valid ()) {
    return;
  }

  std::string technology;
  if (cv_ref->layout ().technology ()) {
    technology = cv_ref->layout ().technology ()->name ();
  }

  m_editor_hooks = edt::EditorHooks::get_editor_hooks (technology);
  call_editor_hooks<lay::CellViewRef &> (m_editor_hooks, &edt::EditorHooks::begin_edit, (lay::CellViewRef &) cv_ref);
}

} // namespace edt


