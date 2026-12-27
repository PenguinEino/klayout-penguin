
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

#include "edtShapeService.h"
#include "edtMainService.h"
#include "edtPathService.h"
#include "edtPropertiesPages.h"
#include "layLayoutView.h"
#include "layEditorOptionsPage.h"
#include "dbEdgeProcessor.h"
#include "dbPolygonTools.h"
#include "dbPropertiesRepository.h"
#include "dbEditGuard.h"

#if defined(HAVE_QT)
#  include "layTipDialog.h"
#endif

namespace edt
{

// -----------------------------------------------------------------------------
//  ShapeEditService implementation

const char *ShapeEditService::connection_configure_name () { return "connection-toolkit-widget-value"; }
const char *ShapeEditService::connection_function_name () { return "connection-toolkit-widget-commit"; }

ShapeEditService::ShapeEditService (db::Manager *manager, lay::LayoutViewBase *view, db::ShapeIterator::flags_type shape_types)
  : edt::Service (manager, view, shape_types), 
    m_layer (0), m_cv_index (0), mp_cell (0), mp_layout (0), m_combine_mode (CM_Add), m_update_edit_layer_enabled (true)
{
  view->current_layer_changed_event.add (this, &ShapeEditService::update_edit_layer);
}

bool 
ShapeEditService::configure (const std::string &name, const std::string &value)
{
  if (name == cfg_edit_combine_mode) {
    CMConverter ().from_string (value, m_combine_mode);
    return false; // pass to other plugins
  } else {
    return edt::Service::configure (name, value);
  }
}
  
void
ShapeEditService::activated ()
{
  edt::Service::activated ();

  if (view () == lay::LayoutView::current ()) {
    lay::LayerPropertiesConstIterator cl = view ()->current_layer ();
    update_edit_layer (cl);
  }
}

void
ShapeEditService::config_recent_for_layer (const db::LayerProperties &lp, int cv_index)
{
  if (lp.is_null ()) {
    return;
  }

  lay::EditorOptionsPageCollection *eo_pages = view ()->editor_options_pages ();
  if (! eo_pages) {
    return;
  }

  auto pages = eo_pages->editor_options_pages ();
  for (auto op = pages.begin (); op != pages.end (); ++op) {
    if ((*op)->for_plugin_declaration (plugin_declaration ())) {
      (*op)->config_recent_for_layer (dispatcher (), lp, cv_index);
    }
  }
}

void
ShapeEditService::get_edit_layer ()
{
  lay::LayerPropertiesConstIterator cl = view ()->current_layer ();

  if (cl.is_null ()) {
    throw tl::Exception (tl::to_string (tr ("Please select a layer first")));
  } else if (! cl->valid (true)) {
    throw tl::Exception (tl::to_string (tr ("The selected layer is not valid")));
  }

#if defined(HAVE_QT)
  if (! cl->visible (true)) {
    lay::TipDialog td (QApplication::activeWindow (),
                       tl::to_string (tr ("You are now drawing on a hidden layer. The result won't be visible.")),
                       "drawing-on-invisible-layer");
    td.exec_dialog ();
  }
#endif

  int cv_index = cl->cellview_index ();
  const lay::CellView &cv = view ()->cellview (cv_index);

  if (cv_index < 0 || ! cv.is_valid ()) {
    throw tl::Exception (tl::to_string (tr ("Please select a cell first")));
  }

  int layer = cl->layer_index ();
  if (layer < 0 || ! cv->layout ().is_valid_layer ((unsigned int) layer)) {

    if (cl->has_children ()) {
      throw tl::Exception (tl::to_string (tr ("Please select a valid drawing layer first")));
    } else {

      //  create this layer now
      const lay::ParsedLayerSource &source = cl->source (true /*real*/);

      db::LayerProperties db_lp = source.layer_props ();
      cv->layout ().insert_layer (db_lp);

      //  update the layer index inside the layer view
      cl->realize_source ();
        
      //  Hint: we could have taken the new index from insert_layer, but this 
      //  is a nice test:
      layer = cl->layer_index ();
      tl_assert (layer >= 0);

    }
  }

  if (cv.cell ()->is_proxy ()) {
    throw tl::Exception (tl::to_string (tr ("Cannot put a shape into a PCell or library cell")));
  }

  m_layer = (unsigned int) layer;
  m_cv_index = (unsigned int) cv_index;
  m_trans = (cl->trans ().front () * db::CplxTrans (cv->layout ().dbu ()) * cv.context_trans ()).inverted ();
  mp_layout = &(cv->layout ());
  mp_cell = cv.cell ();

  view ()->set_active_cellview_index_silent (cv_index);
}

void
ShapeEditService::change_edit_layer (const db::LayerProperties &lp)
{
  if (! mp_layout) {
    return;
  }

  int layer = mp_layout->get_layer_maybe (lp);
  if (layer < 0) {
    layer = mp_layout->insert_layer (lp);
  }
  m_layer = (unsigned int) layer;

  lay::set_or_request_current_layer (view (), lp, m_cv_index);

  if (editing ()) {
    close_editor_hooks (false);
  }

  view ()->set_active_cellview_index_silent (m_cv_index);

  //  fetches the last configuration for the given layer
  config_recent_for_layer (lp, m_cv_index);

  if (editing ()) {
    open_editor_hooks ();
  }
}

void
ShapeEditService::set_layer (const db::LayerProperties &lp, unsigned int cv_index)
{
  const lay::CellView &cv = view ()->cellview (cv_index);
  if (! cv.is_valid ()) {
    return;
  }

  int layer = cv->layout ().get_layer_maybe (lp);
  if (layer < 0) {
    layer = cv->layout ().insert_layer (lp);
  }

  m_layer = (unsigned int) layer;
  m_cv_index = cv_index;
  mp_layout = &(cv->layout ());
  mp_cell = cv.cell ();

  m_update_edit_layer_enabled = false;

  try {

    auto cl = view ()->find_layer (cv_index, lp);
    if (! cl.is_null ()) {
      view ()->set_current_layer (cl);
      m_trans = (cl->trans ().front () * db::CplxTrans (cv->layout ().dbu ()) * cv.context_trans ()).inverted ();
    } else {
      m_trans = (db::CplxTrans (cv->layout ().dbu ()) * cv.context_trans ()).inverted ();
    }

    m_update_edit_layer_enabled = true;

  } catch (...) {
    m_update_edit_layer_enabled = true;
    throw;
  }
}

void
ShapeEditService::update_edit_layer (const lay::LayerPropertiesConstIterator &cl)
{
  if (! m_update_edit_layer_enabled) {
    return;
  }

  if (cl.is_null () || cl->has_children ()) {
    return;
  }

  int cv_index = cl->cellview_index ();
  const lay::CellView &cv = view ()->cellview (cv_index);
  if (cv_index < 0 || ! cv.is_valid ()) {
    return;
  }

  //  NOTE: we don't want side effects during this operation - i.e. some that
  //  change the selection. Hence no events here.
  view ()->set_active_cellview_index_silent (cv_index);

  const lay::ParsedLayerSource &source = cl->source (true /*real*/);
  int layer = cl->layer_index ();
  db::LayerProperties db_lp = source.layer_props ();

  if (! editing ()) {

    if (layer < 0 || ! cv->layout ().is_valid_layer ((unsigned int) layer)) {
      config_recent_for_layer (db_lp, cv_index);
    } else {
      config_recent_for_layer (cv->layout ().get_properties ((unsigned int) layer), cv_index);
    }

  } else {

    if (layer < 0 || ! cv->layout ().is_valid_layer ((unsigned int) layer)) {

      //  create this layer now
      cv->layout ().insert_layer (db_lp);

      //  update the layer index inside the layer view
      cl->realize_source ();

      //  Hint: we could have taken the new index from insert_layer, but this
      //  is a nice test:
      layer = cl->layer_index ();
      tl_assert (layer >= 0);

    }

    m_layer = (unsigned int) layer;
    m_cv_index = (unsigned int) cv_index;
    m_trans = (cl->trans ().front () * db::CplxTrans (cv->layout ().dbu ()) * cv.context_trans ()).inverted ();
    mp_layout = &(cv->layout ());
    mp_cell = cv.cell ();

    close_editor_hooks (false);

    //  fetches the last configuration for the given layer
    config_recent_for_layer (cv->layout ().get_properties ((unsigned int) layer), cv_index);

    open_editor_hooks ();

  }
}

void
ShapeEditService::tap (const db::DPoint &initial)
{
  if (editing ()) {
    get_edit_layer ();
  } else {
    begin_edit (initial);
  }
}

/**
 *  @brief Deliver a good interpolation between two points m and p
 *
 *  This method uses an intermediate point o to determine the edge that is emerged from point m.
 *  An edge is searched that emerges from p and intersects with the m->o edge in a way that the intersection
 *  point is closest to o.
 *
 *  This method returns the intersection point ("new o") and a flag if the search was successful (.first of return value).
 */
std::pair <bool, db::DPoint>
ShapeEditService::interpolate (const db::DPoint &m, const db::DPoint &o, const db::DPoint &p) const
{
  if (fabs (m.x () - o.x ()) < 1e-6 && fabs (m.y () - o.y ()) < 1e-6) {
    return std::pair <bool, db::DPoint> (false, db::DPoint ());
  }

  std::vector <db::DVector> delta;
  delta.reserve (4);
  delta.push_back (db::DVector (1.0, 0.0));
  delta.push_back (db::DVector (0.0, 1.0));
  if (connect_ac () == lay::AC_Diagonal) {
    delta.push_back (db::DVector (1.0, -1.0));
    delta.push_back (db::DVector (1.0, 1.0));
  }

  bool c_set = false;
  db::DPoint c;
  for (std::vector <db::DVector>::const_iterator d = delta.begin (); d != delta.end (); ++d) {
    std::pair <bool, db::DPoint> ip = db::DEdge (m, o).cut_point (db::DEdge (p - *d, p));
    if (ip.first && (! c_set || o.sq_distance (ip.second) < o.sq_distance (c))) {
      c = ip.second;
      c_set = true;
    }
  }

  return std::make_pair (c_set, c);
}

double
ShapeEditService::keeps_points (const std::vector<db::DPoint> &points, double *apart, size_t least)
{
  if (points.size () < least || connect_ac () != lay::AC_Ortho || combine_mode () != CM_Add || m_editor_hooks.empty () ||
      ! manager () || ! db::EditGuard::attached (manager ())) {
    return -1.0;
  }
  std::vector<db::Point> placed;
  for (auto p = points.begin (); p + 1 != points.end (); ++p) {
    placed.push_back (trans () * *p);
  }
  db::Shapes tmp (true);
  const db::DVector answer = constrain (m_editor_hooks, "placed", points.back (), edit_grid (),
                                        tmp.insert (db::Path (placed.begin (), placed.end (), 0)), trans ().inverted ());
  if (apart) {
    *apart = answer.y ();
  }
  return answer.x () > 0.0 ? answer.x () : -1.0;
}

bool
ShapeEditService::add_corner (std::vector<db::DPoint> &points, double tolerance)
{
  const db::DPoint last = points.end () [-2];
  db::DPoint &p = points.back ();

  db::DVector before;
  for (auto q = points.end () - 2; q != points.begin () && before.length () < 1e-6; ) {
    before = last - *--q;
  }

  const double dx = fabs (p.x () - last.x ()), dy = fabs (p.y () - last.y ());
  const bool first = before.length () < 1e-6;  //  All clicks are at the same place, so there is no edge to turn from
  if (first && tolerance <= 0.0) {
    return false;
  }
  if (first || std::min (dx, dy) <= std::max (1e-6, std::min (tolerance, std::max (dx, dy) / 5.0))) {
    //  Straight but for the hand
    if (dx < dy) {
      p.set_x (last.x ());
    } else {
      p.set_y (last.y ());
    }
    if (tolerance > 0.0 && db::sprod (p - last, before) < -1e-9) {
      p = last;  //  It would only fold back over the last edge
    }
    return false;
  }

  //  Turn at the placed point, then go along the edge before it
  const db::DPoint corner = fabs (before.x ()) >= fabs (before.y ()) ? db::DPoint (last.x (), p.y ()) : db::DPoint (p.x (), last.y ());
  points.insert (points.end () - 1, corner);
  return true;
}

void 
ShapeEditService::do_mouse_move_inactive (const db::DPoint &p)
{
  //  display the next (snapped) position where editing would start
  db::DPoint pp = snap (p);
  std::string pos = std::string ("x: ") + tl::micron_to_string (pp.x ()) + 
                    std::string ("  y: ") + tl::micron_to_string (pp.y ());
  view ()->message (pos);
}

//  Property names can have more than one value. Consume each exact pair
//  once rather than picking an arbitrary value for a name.
static db::properties_id_type
common_properties (db::properties_id_type a, db::properties_id_type b)
{
  const auto &left = db::properties (a);
  const auto &right = db::properties (b);
  db::PropertiesSet::map_type remaining (right.begin (), right.end ());
  db::PropertiesSet common;
  for (auto p = left.begin (); p != left.end (); ++p) {
    auto range = remaining.equal_range (p->first);
    for (auto q = range.first; q != range.second; ++q) {
      if (p->second == q->second) {
        common.insert_by_id (p->first, p->second);
        remaining.erase (q);
        break;
      }
    }
  }
  return db::properties_id (common);
}

//  A merge can leave point-touching contours separate. Property ownership
//  follows the original area, not the input bounding box or a shared vertex.
db::properties_id_type
merged_properties (db::EdgeProcessor &ep, const db::Polygon &output, const std::vector<db::Shape> &sources)
{
  bool found = false;
  db::properties_id_type id = 0;
  std::vector<db::Polygon> result (1, output), source (1);
  for (auto s = sources.begin (); s != sources.end (); ++s) {
    if (! s->bbox ().overlaps (output.box ()) || (found && s->prop_id () == id)) {
      continue;
    }
    s->polygon (source.front ());
    std::vector<db::Polygon> common;
    ep.boolean (source, result, common, db::BooleanOp::And);
    if (! common.empty ()) {
      id = found ? common_properties (id, s->prop_id ()) : s->prop_id ();
      if (! id) {
        return 0;
      }
      found = true;
    }
  }
  return id;
}

template <class Insert>
bool
ShapeEditService::veto_shapes (const std::vector<db::Shape> &removed, const Insert &insert)
{
  if (m_editor_hooks.empty () || ! manager () || ! manager ()->is_enabled () ||
      manager ()->transacting () || manager ()->replaying () || ! db::EditGuard::attached (manager ())) {
    return false;
  }

  try {
    auto h = m_editor_hooks.begin ();
    while (h != m_editor_hooks.end () && ! wants_shape_veto (h.operator-> ())) {
      ++h;
    }
    if (h == m_editor_hooks.end ()) {
      return false;
    }

    db::Shapes scratch (true);
    insert (scratch);
    std::vector<db::Shape> added;
    for (auto s = scratch.begin (db::ShapeIterator::All); ! s.at_end (); ++s) {
      added.push_back (*s);
    }

    lay::CellViewRef cv (view ()->cellview_ref (cv_index ()));
    for (; h != m_editor_hooks.end (); ++h) {
      tl::shared_ptr<EditorHooks> hook (h.operator-> ());
      if (request_shape_veto (hook.operator-> (), cv, layer (), removed, added)) {
        return true;
      }
    }
  } catch (tl::CancelException &) {
    return false;
  } catch (tl::Exception &ex) {
    tl::error << ex.msg ();
  } catch (std::exception &ex) {
    tl::error << ex.what ();
  }
  return false;
}

bool
ShapeEditService::finish_shape (bool delivered)
{
  if (delivered) {
    commit_recent ();
  }
  //  After a rejection the hooks are opened again by the next input. Until
  //  then they can show the reason without a preview replacing it.
  close_editor_hooks (delivered);
  if (! delivered) {
    keep_editing ();
  }
  return delivered;
}

void
ShapeEditService::do_resume_edit ()
{
  //  A layer change can have opened them already.
  if (m_editor_hooks.empty () && ! view ()->current_layer ().is_null ()) {
    open_editor_hooks ();
  }
}

bool
ShapeEditService::commit_shapes (db::Transaction &transaction)
{
  if (! manager () || ! manager ()->transacting () || transaction.is_empty ()) {
    return true;
  }
  transaction.close ();
  //  An early veto also skips commit_shapes. Only a nonempty transaction
  //  that failed to reach the undo history counts as a rollback.
  m_shape_rolled_back = manager ()->transaction_id_for_undo () != transaction.id ();
  return ! m_shape_rolled_back;
}

//  Preview and commit consume the same ordered, property-bearing replacement.
//  The consumer must finish before the local output vectors expire.
template <class Consumer>
static bool
combine_shape (const db::Shapes &background, const db::Polygon &poly, combine_mode_type mode, Consumer consume)
{
  std::vector<db::Shape> shapes;
  std::vector<db::Polygon> result;
  std::vector<db::properties_id_type> properties;

  std::vector<db::Polygon> input;
  input.push_back (poly);

  std::vector<db::Polygon> input_left;
  if (mode == CM_Diff) {
    input_left = input;
  }

  db::EdgeProcessor ep;
  bool any = false;

  db::ShapeIterator s = background.begin_touching (poly.box (), db::ShapeIterator::Polygons | db::ShapeIterator::Paths | db::ShapeIterator::Boxes);
  while (! s.at_end ()) {

    std::vector<db::Polygon> subject;
    subject.push_back (db::Polygon ());
    s->polygon (subject.back ());

    if (db::interact_pp (poly, subject.back ())) {

      any = true;

      if (mode == CM_Merge) {
        ep.boolean (subject, input, result, db::BooleanOp::Or);
        input = result;
        input_left.clear ();
        input_left.swap (result);
      } else if (mode == CM_Erase) {
        ep.boolean (subject, input, result, db::BooleanOp::ANotB);
      } else if (mode == CM_Mask) {
        ep.boolean (subject, input, result, db::BooleanOp::And);
      } else if (mode == CM_Diff) {
        ep.boolean (subject, input, result, db::BooleanOp::ANotB);
        std::vector<db::Polygon> l;
        ep.boolean (input_left, subject, l, db::BooleanOp::ANotB);
        l.swap (input_left);
      }

      //  Erase, mask and the subject side of difference append pieces
      //  from exactly this original shape.
      if (mode != CM_Merge) {
        properties.resize (result.size (), s->prop_id ());
      }
      shapes.push_back (*s);

    }

    ++s;

  }

  //  An isolated Diff already emits the entire input through input_left.
  if (! any && mode == CM_Merge) {
    result = input;
    properties.resize (result.size (), 0);
  }

  if (mode == CM_Merge && any) {
    result.swap (input_left);
    for (auto p = result.begin (); p != result.end (); ++p) {
      properties.push_back (merged_properties (ep, *p, shapes));
    }
  }

  tl_assert (properties.size () == result.size ());
  //  Use the same output for preflight and insertion, including property IDs.
  auto add_results = [&] (db::Shapes &out) {
    for (size_t i = 0; i < result.size (); ++i) {
      if (properties[i]) {
        out.insert (db::PolygonWithProperties (result[i], properties[i]));
      } else {
        out.insert (result[i]);
      }
    }
    //  Input-only difference pieces have no background properties.
    for (std::vector<db::Polygon>::const_iterator p = input_left.begin (); p != input_left.end (); ++p) {
      out.insert (*p);
    }
  };
  return consume (shapes, add_results);
}

std::vector<db::Shape>
preview_boolean (const db::Shapes &background, const db::Polygon &poly, const std::string &mode, db::Shapes &scratch)
{
  combine_mode_type op = CM_Add;
  CMConverter ().from_string (mode, op);
  if (op == CM_Add || scratch.layout () || ! scratch.empty () || &background == &scratch) {
    throw tl::Exception ("Expected a Boolean operation and empty detached scratch shapes");
  }
  std::vector<db::Shape> removed;
  combine_shape (background, poly, op, [&] (const auto &sources, const auto &insert) {
    removed = sources;
    insert (scratch);
    return true;
  });
  return removed;
}

bool
ShapeEditService::deliver_shape (const db::Polygon &poly)
{
  if (m_combine_mode == CM_Add) {

    if (veto_shapes ({}, [&] (db::Shapes &out) { out.insert (poly); })) {
      return false;
    }
    db::Transaction transaction (manager (), tl::to_string (tr ("Create polygon")));
    cell ().shapes (layer ()).insert (poly);
    return commit_shapes (transaction);
  }

  return combine_shape (cell ().shapes (layer ()), poly, m_combine_mode, [&] (const auto &shapes, const auto &add_results) {
    if (veto_shapes (shapes, add_results)) {
      return false;
    }

    db::Transaction transaction (manager (), tl::to_string (tr ("Combine shape with background")));

    //  Erase existing shapes
    for (std::vector<db::Shape>::const_iterator s = shapes.begin (); s != shapes.end (); ++s) {
      cell ().shapes (layer ()).erase_shape (*s);
    }

    add_results (cell ().shapes (layer ()));
    return commit_shapes (transaction);
  });
}

bool
ShapeEditService::deliver_shape (const db::Path &path)
{
  if (m_combine_mode == CM_Add) {
    if (veto_shapes ({}, [&] (db::Shapes &out) { out.insert (path); })) {
      return false;
    }
    db::Transaction transaction (manager (), tl::to_string (tr ("Create path")));
    cell ().shapes (layer ()).insert (path);
    return commit_shapes (transaction);
  } else {
    return deliver_shape (path.polygon ());
  }
}

bool
ShapeEditService::deliver_shape (const db::Box &box)
{
  if (m_combine_mode == CM_Add) {
    if (veto_shapes ({}, [&] (db::Shapes &out) { out.insert (box); })) {
      return false;
    }
    db::Transaction transaction (manager (), tl::to_string (tr ("Create box")));
    cell ().shapes (layer ()).insert (box);
    return commit_shapes (transaction);
  } else {
    return deliver_shape (db::Polygon (box));
  }
}

void
ShapeEditService::deliver_shape (const db::Point &point)
{
  if (m_combine_mode == CM_Add) {
    db::Transaction transaction (manager (), tl::to_string (tr ("Create point")));
    cell ().shapes (layer ()).insert (point);
  }
}

void
ShapeEditService::open_editor_hooks ()
{
  std::string technology;
  if (mp_layout && mp_layout->technology ()) {
    technology = mp_layout->technology ()->name ();
  }

  m_editor_hooks = edt::EditorHooks::get_editor_hooks (technology);

  lay::CellViewRef cv_ref (view ()->cellview_ref (m_cv_index));
  call_editor_hooks<lay::CellViewRef &, const lay::LayerProperties &> (m_editor_hooks, &edt::EditorHooks::begin_create_shapes, cv_ref, *view ()->current_layer ());
}

void
ShapeEditService::close_editor_hooks (bool with_commit)
{
  //  Consume the outcome before dispatch. A hook can start another edit,
  //  throw or stop delivery to later hooks.
  const bool rolled_back = m_shape_rolled_back;
  m_shape_rolled_back = false;
  if (with_commit) {
    call_editor_hooks (m_editor_hooks, &edt::EditorHooks::commit_shapes);
  }
  call_editor_hooks (m_editor_hooks, &edt::EditorHooks::finish_create_shapes, rolled_back);

  m_editor_hooks.clear ();
}

template <class Shape>
db::DPoint
ShapeEditService::constrain_shape (const char *tool, const db::DPoint &target, const Shape &shape, const db::DPoint *previous)
{
  if (combine_mode () == CM_Add && ! m_editor_hooks.empty () && db::EditGuard::attached (manager ())) {
    db::Shapes tmp (true);
    db::DVector delta = constrain (m_editor_hooks, tool, target, edit_grid (), tmp.insert (shape), trans ().inverted ());
    if (delta != db::DVector ()) {
      // A diagonal projection can put the last accepted vertex halfway
      // between edit grid lines. Staying there creates no new coordinate.
      if (previous && previous->equal (target + delta)) {
        return *previous;
      }
      db::DPoint corrected = snap (target + delta);
      if (corrected.equal (target + delta)) {
        return corrected;
      }
    }
  }
  return target;
}

template db::DPoint ShapeEditService::constrain_shape<db::Box> (const char *, const db::DPoint &, const db::Box &, const db::DPoint *);
template db::DPoint ShapeEditService::constrain_shape<db::Path> (const char *, const db::DPoint &, const db::Path &, const db::DPoint *);
template db::DPoint ShapeEditService::constrain_shape<db::Polygon> (const char *, const db::DPoint &, const db::Polygon &, const db::DPoint *);

template <class Shape>
bool
ShapeEditService::veto_point (const char *tool, const Shape &shape)
{
  if (combine_mode () != CM_Add || m_editor_hooks.empty () || ! manager () || manager ()->transacting () ||
      ! db::EditGuard::attached (manager ())) {
    return false;
  }
  db::Shapes tmp (true);
  return request_point_veto (m_editor_hooks, tool, tmp.insert (shape), trans ().inverted ());
}

template bool ShapeEditService::veto_point<db::Box> (const char *, const db::Box &);
template bool ShapeEditService::veto_point<db::Path> (const char *, const db::Path &);

template <class Shape>
void
ShapeEditService::deliver_shape_to_hooks (const Shape &shape)
{
  db::Shapes tmp (true);
  db::Shape s = tmp.insert (shape);
  call_editor_hooks<const db::Shape &, const db::CplxTrans &> (m_editor_hooks, &edt::EditorHooks::create_shape, s, trans ().inverted ());
}

//  explicit instantiations
template void ShapeEditService::deliver_shape_to_hooks<db::Polygon> (const db::Polygon &);
template void ShapeEditService::deliver_shape_to_hooks<db::Path> (const db::Path &);
template void ShapeEditService::deliver_shape_to_hooks<db::Box> (const db::Box &);
template void ShapeEditService::deliver_shape_to_hooks<db::Point> (const db::Point &);
template void ShapeEditService::deliver_shape_to_hooks<db::Text> (const db::Text &);

} // namespace edt

