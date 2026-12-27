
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


#include "edtPolygonService.h"

#include "layLayoutViewBase.h"
#include "layEditorOptionsPage.h"

#if defined(HAVE_QT)
#  include "edtPropertiesPages.h"
#endif

namespace edt
{

// -----------------------------------------------------------------------------
//  PolygonService implementation

PolygonService::PolygonService (db::Manager *manager, lay::LayoutViewBase *view)
  : ShapeEditService (manager, view, db::ShapeIterator::Polygons),
    m_closure_set (false), m_closure (), m_keeps (-1.0), m_axis (-1), m_open (false)
{
  //  .. nothing yet ..
}

#if defined(HAVE_QT)
std::vector<lay::PropertiesPage *>
PolygonService::properties_pages (db::Manager *manager, QWidget *parent)
{
  std::vector<lay::PropertiesPage *> pages;
  pages.push_back (new edt::PolygonPropertiesPage (this, manager, parent));
  return pages;
}
#endif

void 
PolygonService::do_begin_edit (const db::DPoint &p)
{
  get_edit_layer ();

  db::DPoint pp = snap2 (p);
  m_last = pp;

  m_points.clear ();
  m_points.push_back (pp);
  m_points.push_back (pp);
  m_undo.clear ();
  m_redo.clear ();
  m_closure_set = false;
  m_keeps = -1.0;
  m_axis = -1;
  m_open = false;

  open_editor_hooks ();
  db::Point at = trans () * pp;
  m_last = constrain_shape ("polygon-start", pp, db::Box (at, at));
  m_points.front () = m_points.back () = m_last;

  at = trans () * m_last;
  if (veto_point ("polygon-start", db::Box (at, at))) {
    close_editor_hooks (false);
    reject_click ();
    return;
  }

  update_marker ();
}

/**
 *  @brief The end of the horizontal or vertical edge from the last placed point that is closer to p
 */
db::DPoint
PolygonService::straight (const db::DPoint &p, double apart)
{
  const double dx = fabs (p.x () - m_last.x ()), dy = fabs (p.y () - m_last.y ());

  //  Near 45° the edge does not flicker between both
  if (m_axis < 0 || std::max (dx, dy) <= apart || (m_axis == 0 ? dy - dx : dx - dy) > apart) {
    m_axis = dx < dy ? 1 : 0;
  }
  db::DPoint ends [2] = { db::DPoint (p.x (), m_last.y ()), db::DPoint (m_last.x (), p.y ()) };

  //  Back over the edge before there is no edge. The other direction is left, but not for an unsteady hand.
  db::DVector before;
  for (auto q = m_points.end () - 1; q != m_points.begin () && before.length () < 1e-6; ) {
    before = m_last - *--q;
  }
  if (db::sprod (ends [m_axis] - m_last, before) < -1e-9 && fabs (db::vprod (ends [m_axis] - m_last, before)) < 1e-9) {
    return std::min (dx, dy) <= m_keeps ? m_last : ends [1 - m_axis];
  }
  return ends [m_axis];
}

void 
PolygonService::set_last_point (const db::DPoint &p)
{
  std::vector<db::DPoint> placed = m_points;
  if (placed.size () >= 2) {
    placed.end () [-2] = m_last;
  }
  placed.back () = snap2 (p);
  double apart = 0.0;
  m_keeps = keeps_points (placed, &apart, 2);
  if (m_keeps >= 0.0) {
    m_points.swap (placed);
    m_points.back () = straight (m_points.back (), apart);
    return;
  }

  m_points.back () = snap2 (p, m_last);

  //  for manhattan polygons allow some movement of the projected edge
  if (m_points.size () >= 3 && connect_ac () == lay::AC_Ortho) {

    db::DPoint p_grid = snap2 (p);
    std::pair<bool, db::DPoint> ip = interpolate (m_points.end ()[-3], m_last, p_grid);
    if (ip.first) {

      m_points.end ()[-2] = ip.second;
      m_points.back () = p_grid;

    }

  } else if (m_points.size () >= 2) {
    m_points.end ()[-2] = m_last;
  }
}

void
PolygonService::do_mouse_move_inactive (const db::DPoint &p)
{
  lay::PointSnapToObjectResult snap_details = snap2_details (p);
  mouse_cursor_from_snap_details (snap_details);
}

void
PolygonService::do_delete ()
{
  if (! m_undo.empty ()) {
    const State previous = m_undo.back ();
    m_undo.pop_back ();
    m_redo.push_back (state ());
    restore (previous);
  } else {
    //  Only the start is left. The next step back gives up the drawing.
    edit_cancel ();
  }
}

bool
PolygonService::can_redo_step () const
{
  return ! m_redo.empty ();
}

void
PolygonService::do_redo ()
{
  if (! m_redo.empty ()) {
    const State next = m_redo.back ();
    m_redo.pop_back ();
    m_undo.push_back (state ());
    restore (next);
  }
}

PolygonService::State
PolygonService::state () const
{
  return State { m_points, m_last, m_before_click };
}

//  The corners come back as they were. The last point stays at the pointer.
void
PolygonService::restore (const State &state)
{
  m_points = state.points;
  m_last = state.last;
  m_before_click = state.before_click;
  m_axis = -1;

  //  A script knows the fixed points from the clicks only
  std::vector<db::Point> fixed;
  for (auto p = m_points.begin (); p + 1 != m_points.end (); ++p) {
    fixed.push_back (trans () * *p);
  }
  fixed.back () = trans () * m_last;
  constrain_shape ("polygon-fixed", m_last, db::Path (fixed.begin (), fixed.end (), 0));

  do_mouse_move (mouse_pos ());
}

void
PolygonService::do_mouse_move (const db::DPoint &p)
{
  do_mouse_move_inactive (p);

  set_cursor (lay::Cursor::cross);
  if (m_points.size () >= 2) {
    set_last_point (p);
  }
  add_closure ();
  if (m_points.size () < 2 || editor_hooks ().empty ()) {
    update_marker ();
    return;
  }
  const std::vector<db::DPoint> raw = m_points;
  bool adjusted = constrain_last_point ();
  update_marker ();
  if (adjusted) {
    m_points = raw;
    add_closure ();
  }
}

bool
PolygonService::constrain_last_point ()
{
  if (m_points.size () < 2 || editor_hooks ().empty ()) {
    return false;
  }
  db::DPoint target = m_points.back ();
  if (m_points.size () == 2) {
    db::Box extent (trans () * m_points.front (), trans () * target);
    m_points.back () = constrain_shape ("polygon-edge", target, extent, &m_last);
    return m_points.back () != target;
  }
  const char *tool = "polygon";
  const db::DPoint previous = m_points.end ()[-2];
  if (m_closure_set) {
    //  A horizontal or vertical working edge may carry an uncommitted
    //  closing corner. Never drag an earlier, explicitly clicked vertex.
    if (target.x () == m_closure.x () && target.y () == previous.y ()) {
      tool = "polygon-close-x";
    } else if (target.y () == m_closure.y () && target.x () == previous.x ()) {
      tool = "polygon-close-y";
    } else if (m_keeps >= 0.0 && (m_closure.x () == previous.x () || m_closure.y () == previous.y ())) {
      //  The closing corner ahead on the same edge stays
      tool = "polygon-constrained";
    } else {
      //  Any correction moves the closing corner in its own way
      tool = "polygon-free";
    }
  }
  db::Polygon polygon = get_polygon (true);
  if (! m_closure_set) {
    //  Hull normalization can reverse the click order. Identify the working
    //  edge for free-angle snaps without constraining the provisional return
    //  to the first vertex. Use the effective mode including mouse modifiers.
    tool = "polygon-constrained";
    if (connect_ac () == lay::AC_Any && polygon.hull ().size () >= 3) {
      db::Point end = trans () * target;
      db::Point anchor = trans () * previous;
      db::Point last = polygon.hull () [polygon.hull ().size () - 1];
      for (auto p = polygon.begin_hull (); p != polygon.end_hull (); ++p) {
        if (*p == end) {
          tool = last == anchor ? "polygon-forward" : "polygon-reverse";
          break;
        }
        last = *p;
      }
    }
  }
  db::DPoint adjusted = constrain_shape (tool, target, polygon, &m_last);
  if (adjusted == target) {
    return false;
  }
  if (m_keeps >= 0.0) {
    //  The last click stays, so there is only the way along the edge
    if (adjusted.x () != previous.x () && adjusted.y () != previous.y ()) {
      return false;
    }
    m_points.back () = adjusted;
    add_closure ();
    return true;
  }
  const db::DVector shift = adjusted - target;
  //  In an orthogonal drawing the pointer drags the last click along its own
  //  edge. A correction across the working edge takes it along as well.
  db::DVector dragged;
  if (m_points.size () >= 3 && connect_ac () == lay::AC_Ortho) {
    const db::DPoint &before = m_points.end ()[-3];
    if (db::coord_traits<double>::equal (previous.x (), target.x ()) && db::coord_traits<double>::equal (previous.y (), before.y ())) {
      dragged = db::DVector (shift.x (), 0.0);
    } else if (db::coord_traits<double>::equal (previous.y (), target.y ()) && db::coord_traits<double>::equal (previous.x (), before.x ())) {
      dragged = db::DVector (0.0, shift.y ());
    }
  }
  m_points.end ()[-2] += dragged;
  m_points.back () = adjusted;
  //  The closing corner may change sides or become needless. That is no reason to
  //  keep the vertex where the script does not allow it: the preview and the click
  //  check the outline that comes out.
  add_closure ();
  return true;
}

bool
PolygonService::veto_last_point ()
{
  std::vector<db::Point> points;
  points.reserve (m_points.size ());
  for (auto p = m_points.begin (); p != m_points.end (); ++p) {
    points.push_back (trans () * *p);
  }
  return veto_point ("polygon", db::Path (points.begin (), points.end (), 0));
}

bool 
PolygonService::do_mouse_click (const db::DPoint &p)
{
  if (m_points.size () >= 1) {
    const State previous = state ();
    const std::vector<db::DPoint> &points = previous.points;
    db::DPoint next = constrain_last_point () || m_keeps >= 0.0 ? m_points.back () : p;
    if (veto_last_point ()) {
      m_points = points;
      add_closure ();
      finish_shape (false);
      reject_click ();
      return false;
    }
    m_undo.push_back (previous);
    m_redo.clear ();
    m_before_click = m_last;
    m_last = m_points.back ();
    m_axis = -1;
    m_points.push_back (db::DPoint ());
    set_last_point (next);
  }
  //  do not do a add_closure here - this will not work since we may have two identical points on top.
  return false;
}

void 
PolygonService::do_finish_edit (bool accept)
{
  const std::vector<db::DPoint> points = m_points;
  const db::DPoint last = m_last;
  if (accept) {
    constrain_last_point ();
    //  add a dummy point in this case for the current one
    m_last = m_points.back ();
    m_points.push_back (db::DPoint ());
  }

  //  No edge at another angle, and no corners that nobody has asked for
  const db::Box at (trans () * m_last, trans () * m_last);
  const bool refused = m_open && veto_point ("polygon-open", at);

  if (! finish_shape (! refused && deliver_shape (get_polygon (false)))) {
    //  Undo the input that was rejected: the dummy point added for the Enter
    //  key or the click before the double click.
    m_points = points;
    m_last = last;
    if (! accept && ! m_undo.empty ()) {
      //  An orthogonal segment may have moved the point before.
      m_points = m_undo.back ().points;
      m_last = m_points.end () [-2] = m_before_click;
      m_undo.pop_back ();
    }
    add_closure ();
    update_marker ();
  }
}

void
PolygonService::function (const std::string &name, const std::string &value)
{
  if (name == ShapeEditService::connection_function_name ()) {

    try {

      db::DVector dim;
      tl::from_string (value, dim);

      if (m_points.size () >= 2) {

        resume_editing ();
        const State previous = state ();
        if (m_keeps >= 0.0) {
          //  From the placed point, with a corner if both numbers are there
          m_points.back () = m_last + dim;
          add_corner (m_points, 0.0);
          add_closure ();
        } else {
          m_points.back () = m_points.end () [-2] + dim;
        }
        if (veto_last_point ()) {
          m_points = previous.points;
          finish_shape (false);
          return;
        }
        m_undo.push_back (previous);
        m_redo.clear ();
        m_before_click = m_last;
        m_last = m_points.back ();
        m_axis = -1;
        m_points.push_back (m_last);
        m_keeps = keeps_points (m_points);

        update_marker ();

      }

    } catch (...) {
    }

  }
}

db::Polygon
PolygonService::get_polygon (bool editing) const
{
  db::Polygon poly;

  if (! editing && m_points.size () + (m_closure_set ? 1 : 0) < 4) {
    throw tl::Exception (tl::to_string (tr ("A polygon must have at least 3 points")));
  }

  std::vector<db::Point> points_dbu;
  points_dbu.reserve (m_points.size () + 1);

  //  one point is reserved for the current one
  for (std::vector<db::DPoint>::const_iterator p = m_points.begin (); p + 1 != m_points.end (); ++p) {
    points_dbu.push_back (trans () * *p);
  }
  if (editing) {
    points_dbu.push_back (trans () * m_points.back ());
  }
  if (m_closure_set) {
    points_dbu.push_back (trans () * m_closure);
  }

  poly.assign_hull (points_dbu.begin (), points_dbu.end (), !editing /*compress*/, !editing /*remove reflected*/);

  if (! editing && poly.hull ().size () < 3) {
    throw tl::Exception (tl::to_string (tr ("A polygon must have at least 3 effective points")));
  }

  return poly;
}

void 
PolygonService::do_cancel_edit ()
{
  close_editor_hooks (false);
}

bool 
PolygonService::selection_applies (const lay::ObjectInstPath &sel) const
{
  return !sel.is_cell_inst () && sel.shape ().is_polygon ();
}

void
PolygonService::add_closure ()
{
  m_open = false;
  if (connect_ac () == lay::AC_Any || m_points.size () < 3) {
    m_closure_set = false;
  } else {

    std::vector <db::DVector> delta;
    delta.reserve (4);

    //  Even for diagonal mode, we try to do manhattan closing

    delta.push_back (db::DVector (1.0, 0.0));
    delta.push_back (db::DVector (0.0, 1.0));
//  TODO: for Diagonal mode, this scheme does not work pretty well.
#if 0
    if (connect_ac () == lay::AC_Diagonal) {
      delta.push_back (db::DVector (1.0, -1.0));
      delta.push_back (db::DVector (1.0, 1.0));
    }
#endif

    //  Determine the closing point by determining the one of the possible closing points
    //  (given the angle constraints) that is closest to the current one.

    m_closure = db::DPoint ();
    m_closure_set = false;

    std::vector <db::DPoint>::const_iterator pi;

    db::DPoint p1, pl;

    pi = m_points.begin () + 1; 
    while (pi != m_points.end () - 1 && *pi == m_points [0]) {
      ++pi;
    }
    p1 = *pi;

    pi = m_points.end () - 2; 
    while (pi != m_points.begin () + 1 && *pi == m_points.back ()) {
      --pi;
    }
    pl = *pi;

    //  first try a direct cut between last and first segment ..
    db::DEdge e1 (m_points [0], m_points [1]);
    db::DEdge e2 (m_points.end ()[-2], m_points.back ());

    std::pair <bool, db::DPoint> cp = e1.cut_point (e2);
    if (cp.first && 
        db::sprod (p1 - m_points [0], cp.second - m_points [0]) < 0.99 * p1.distance (m_points [0]) * cp.second.distance (m_points [0]) + 1e-6 &&
        db::sprod (pl - m_points.back (), cp.second - m_points.back ()) < 0.99 * pl.distance (m_points.back ()) * cp.second.distance (m_points.back ()) + 1e-6) {
      m_closure = cp.second;
      m_closure_set = true;
    }

    //  if that is not working out, try to keep one edge any vary the possible edges emerging from 
    //  the other point
    if ( ! m_closure_set) {

      for (std::vector <db::DVector>::const_iterator d1 = delta.begin (); d1 != delta.end (); ++d1) {

        db::DEdge e1 (m_points [0], m_points [0] + *d1);
        db::DEdge e2 (m_points.end ()[-2], m_points.back ());

        std::pair <bool, db::DPoint> cp = e1.cut_point (e2);
        if (cp.first && (! m_closure_set || cp.second.sq_distance (m_points.back ()) < m_closure.sq_distance (m_points.back ())) && 
            db::sprod (p1 - m_points [0], cp.second - m_points [0]) < 0.99 * p1.distance (m_points [0]) * cp.second.distance (m_points [0]) &&
            db::sprod (pl - m_points.back (), cp.second - m_points.back ()) < 0.99 * pl.distance (m_points.back ()) * cp.second.distance (m_points.back ())) {
          m_closure = cp.second;
          m_closure_set = true;
        }
      }

    }

    if ( ! m_closure_set) {

      for (std::vector <db::DVector>::const_iterator d2 = delta.begin (); d2 != delta.end (); ++d2) {

        db::DEdge e1 (m_points [0], m_points [1]);
        db::DEdge e2 (m_points.back (), m_points.back () + *d2);

        std::pair <bool, db::DPoint> cp = e1.cut_point (e2);
        if (cp.first && (! m_closure_set || cp.second.sq_distance (m_points.back ()) < m_closure.sq_distance (m_points.back ())) && 
            db::sprod (p1 - m_points [0], cp.second - m_points [0]) < 0.99 * p1.distance (m_points [0]) * cp.second.distance (m_points [0]) &&
            db::sprod (pl - m_points.back (), cp.second - m_points.back ()) < 0.99 * pl.distance (m_points.back ()) * cp.second.distance (m_points.back ())) {
          m_closure = cp.second;
          m_closure_set = true;
        }
      }

    }

    //  if that is not working out, try each possible variations of edges from start and end point
    if ( ! m_closure_set) {
      for (std::vector <db::DVector>::const_iterator d1 = delta.begin (); d1 != delta.end (); ++d1) {
        for (std::vector <db::DVector>::const_iterator d2 = delta.begin (); d2 != delta.end (); ++d2) {

          db::DEdge e1 (m_points [0], m_points [0] + *d1);
          db::DEdge e2 (m_points.back (), m_points.back () + *d2);

          std::pair <bool, db::DPoint> cp = e1.cut_point (e2);
          if (cp.first && (! m_closure_set || cp.second.sq_distance (m_points.back ()) < m_closure.sq_distance (m_points.back ())) && 
              db::sprod (p1 - m_points [0], cp.second - m_points [0]) < 0.99 * p1.distance (m_points [0]) * cp.second.distance (m_points [0]) &&
              db::sprod (pl - m_points.back (), cp.second - m_points.back ()) < 0.99 * pl.distance (m_points.back ()) * cp.second.distance (m_points.back ())) {
            m_closure = cp.second;
            m_closure_set = true;
          }

        }
      }
    }

    const db::DVector back = m_points.back () - m_points.front ();
    m_open = m_keeps >= 0.0 && ! m_closure_set && fabs (back.x ()) > 1e-6 && fabs (back.y ()) > 1e-6;

  }
}

void
PolygonService::update_marker ()
{
  if (m_points.size () == 2) {

    db::Edge edge (trans () * m_points [0], trans () * m_points [1]);

    lay::Marker *marker = new lay::Marker (view (), cv_index ());
    marker->set (edge, db::VCplxTrans (1.0 / layout ().dbu ()) * trans ().inverted ());
    set_edit_marker (marker);

  } else if (m_points.size () > 2) {

    std::vector<db::Point> points_dbu;
    points_dbu.reserve (m_points.size () + 1);
    for (std::vector<db::DPoint>::const_iterator p = m_points.begin (); p != m_points.end (); ++p) {
      points_dbu.push_back (trans () * *p);
    }

    db::Path path (points_dbu.begin (), points_dbu.end (), 0);

    lay::Marker *marker;
    
    marker = new lay::Marker (view (), cv_index ());
    marker->set (path, db::VCplxTrans (1.0 / layout ().dbu ()) * trans ().inverted ());
    set_edit_marker (marker);

    db::DPoint pl = m_points.back ();

    if (m_closure_set) {

      db::Edge edge (trans () * pl, trans () * m_closure);
      marker = new lay::Marker (view (), cv_index ());
      if (std::abs (edge.dy ()) < std::abs (edge.dx ())) {
        marker->set_frame_pattern (34);
      } else {
        marker->set_frame_pattern (39);
      }
      marker->set (edge, db::VCplxTrans (1.0 / layout ().dbu ()) * trans ().inverted ());
      add_edit_marker (marker);

      pl = m_closure;

    }

    if (! m_open) {
      db::Edge edge (trans () * pl, trans () * m_points.front ());
      marker = new lay::Marker (view (), cv_index ());
      if (std::abs (edge.dy ()) < std::abs (edge.dx ())) {
        marker->set_frame_pattern (34);
      } else {
        marker->set_frame_pattern (39);
      }
      marker->set (edge, db::VCplxTrans (1.0 / layout ().dbu ()) * trans ().inverted ());
      add_edit_marker (marker);
    }

  } else {
    set_edit_marker (0);
  }

  if (m_points.size () >= 2) {
    //  What can be entered starts at the placed point
    db::DVector dim = m_points.back () - (m_keeps >= 0.0 ? m_last : m_points [m_points.size () - 2]);
    view ()->message (std::string ("lx: ") +
                      tl::micron_to_string (dim.x ()) +
                      std::string ("  ly: ") +
                      tl::micron_to_string (dim.y ()) +
                      std::string ("  l: ") +
                      tl::micron_to_string (dim.length ()));
    auto tb = toolbox_widget ();
    if (tb) {
      tb->configure (ShapeEditService::connection_configure_name (), dim.to_string ());
    }
  }

  //  call hooks with new shape
  if (! editor_hooks ().empty ()) {
    call_editor_hooks (editor_hooks (), &edt::EditorHooks::begin_new_shapes);
    try {
      deliver_shape_to_hooks (get_polygon (true));
    } catch (...) {
      //  ignore exceptions
    }
    call_editor_hooks (editor_hooks (), &edt::EditorHooks::end_new_shapes);
  }
}

} // namespace edt
