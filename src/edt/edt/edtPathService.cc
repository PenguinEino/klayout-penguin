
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


#include "edtPathService.h"
#include "edtDialogs.h"
#include "edtPropertiesPages.h"

#include "dbEditGuard.h"
#include "dbLibrary.h"
#include "dbRecursiveShapeIterator.h"
#include "layLayoutViewBase.h"
#include "layEditorOptionsPage.h"
#include "layFinder.h"
#include "layMarker.h"

#include <limits>

namespace edt
{

// -----------------------------------------------------------------------------
//  PathService implementation

PathService::PathService (db::Manager *manager, lay::LayoutViewBase *view)
  : ShapeEditService (manager, view, db::ShapeIterator::Paths), 
    m_configured_width (0.1), m_width (m_configured_width), m_min_width (0.0), m_bgnext (0.0), m_endext (0.0), m_type (Flush), m_needs_update (true), m_keeps (-1.0), m_corner (false), m_placing_via (false), m_via_dir (0)
{
  //  .. nothing yet ..
}

PathService::~PathService ()
{
  //  .. nothing yet ..
}

#if defined(HAVE_QT)
std::vector<lay::PropertiesPage *>
PathService::properties_pages (db::Manager *manager, QWidget *parent)
{
  std::vector<lay::PropertiesPage *> pages;
  if (view ()->is_editable ()) {
    pages.push_back (new edt::EditablePathPropertiesPage (this, manager, parent));
  } else {
    pages.push_back (new edt::PathPropertiesPage (this, manager, parent));
  }
  return pages;
}
#endif

void 
PathService::do_begin_edit (const db::DPoint &p)
{
  get_edit_layer ();

  m_previous_segments.clear ();
  m_routed_clicks.clear ();
  m_redo.clear ();

  db::DPoint pp = snap2 (p);
  m_keeps = -1.0;

  m_points.clear ();
  m_points.push_back (pp);
  m_points.push_back (pp);

  open_editor_hooks ();

  // via_initial also begins an edit, inside the via's transaction.
  update_width ();
  if (can_constrain_first () && ! manager ()->transacting ()) {
    pp = constrain_shape ("path-start", pp, get_path ());
  }
  m_points.front () = m_points.back () = m_start = m_last = m_target = pp;

  if (veto_point ("path-start", get_path ())) {
    close_editor_hooks (false);
    reject_click ();
    return;
  }

  set_edit_marker (new lay::Marker (view (), cv_index ()));
  update_marker ();
}

bool
PathService::do_activated ()
{
  return false;  //  don't start editing immediately
}

void 
PathService::set_last_point (const db::DPoint &p)
{
  m_target = snap2 (p);
  std::vector<db::DPoint> placed = m_points;
  if (placed.size () >= 2) {
    placed.end () [-2] = m_last;
  }
  placed.back () = m_target;
  m_keeps = keeps_points (placed);
  if (m_keeps >= 0.0) {
    //  constrain_path adds the corner, if there is one
    m_points.swap (placed);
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
PathService::do_mouse_move_inactive (const db::DPoint &p)
{
  lay::PointSnapToObjectResult snap_details = snap2_details (p);
  mouse_cursor_from_snap_details (snap_details);
}

void
PathService::do_mouse_move (const db::DPoint &p)
{
  do_mouse_move_inactive (p);

  set_cursor (lay::Cursor::cross);
  if (m_points.size () >= 2) {
    set_last_point (p);
  }

  preview_path ();
}

bool
PathService::can_constrain_first ()
{
  return m_points.size () == 2 && m_previous_segments.empty () && combine_mode () == CM_Add &&
         ! editor_hooks ().empty () && manager () && db::EditGuard::attached (manager ());
}

void
PathService::update_width ()
{
  // The via fixes the start point, but each side has its own width.
  // Re-query the active layer without changing the user's setting.
  m_width = m_configured_width;
  m_min_width = 0.0;
  if (m_points.empty () || combine_mode () != CM_Add ||
      editor_hooks ().empty () || ! manager () || manager ()->transacting () || ! db::EditGuard::attached (manager ())) {
    return;
  }
  db::Shapes scratch (true);
  db::DVector floor = edt::constrain (editor_hooks (), "path-width", m_points.front (), edit_grid (),
                                    scratch.insert (get_path (true)), trans ().inverted ());
  m_min_width = floor.x ();
  if (floor.y () == 0.0 && floor.x () > m_width && floor.x () * trans ().mag () < std::numeric_limits<db::Coord>::max ()) {
    m_width = floor.x ();
  }
}

void
PathService::inherit_width (double width)
{
  //  KLayout recalls the last width used on the new layer. A path under
  //  check keeps its own setting, raised to the minimum of that layer.
  update_width ();
  if (m_min_width > 0.0 && ! db::coord_traits<double>::equal (width, m_configured_width)) {
    dispatcher ()->config_set (cfg_edit_path_width, tl::to_string (width));
    //  avoids update_via() before the first point of the new segment is there
    m_needs_update = false;
    dispatcher ()->config_end ();
    update_width ();
  }
}

void
PathService::config_recent_for_layer (const db::LayerProperties &lp, int cv_index)
{
  const double width = m_configured_width;
  ShapeEditService::config_recent_for_layer (lp, cv_index);

  //  A script can ask for one width on all layers. Only the other settings are
  //  recalled then.
  std::string keep;
  if (view ()->config_get (cfg_edit_path_keep_width, keep) && keep == "true" && ! db::coord_traits<double>::equal (width, m_configured_width)) {
    dispatcher ()->config_set (cfg_edit_path_width, tl::to_string (width));
    dispatcher ()->config_end ();
  }
}

bool
PathService::route_path ()
{
  if (m_points.size () < 2 || combine_mode () != CM_Add || editor_hooks ().empty () ||
      ! manager () || manager ()->transacting () || ! db::EditGuard::attached (manager ())) {
    return false;
  }

  //  Start from the clicked point, not from its orthogonal interpolation
  std::vector<db::DPoint> points = m_points;
  points.end () [-2] = m_last;
  points.back () = m_target;
  m_points.swap (points);
  const db::Path path = request_path_route (editor_hooks (), get_path (), trans ().inverted ());
  m_points.swap (points);
  if (path.points () < 2) {
    return false;
  }

  m_points.clear ();
  const auto t = trans ().inverted ();
  for (db::Path::iterator p = path.begin (); p != path.end (); ++p) {
    m_points.push_back (t * *p);
  }

  //  The point that was placed last can go back on its segment for a bend. A length is entered from what is on display.
  const size_t n = points.size () - 2;
  if (n > 0 && m_points.size () > n + 1 && trans () * m_points [n - 1] == trans () * points [n - 1] &&
      db::Edge (trans () * points [n - 1], trans () * m_last).contains (trans () * m_points [n])) {
    m_shown_last = std::make_pair (m_last, m_points [n]);
  }
  return true;
}

const db::DPoint &
PathService::shown_last () const
{
  return m_shown_last.first == m_last ? m_shown_last.second : m_last;
}

bool
PathService::restore_routed_click ()
{
  if (m_routed_clicks.empty () || m_routed_clicks.back ().size != m_points.size ()) {
    return false;
  }
  const RoutedClick click = m_routed_clicks.back ();
  m_routed_clicks.pop_back ();
  m_points = click.points;
  m_last = m_points.end () [-2] = click.last;
  m_before_click = click.before_click;
  return true;
}

//  Moves the end of what constrain_path has made. The placed points stay.
void
PathService::move_end (const db::DPoint &p)
{
  if (p.equal (m_points.back ())) {
    return;
  }
  if (m_corner) {
    m_points.erase (m_points.end () - 2);
    m_points.back () = p;
    m_corner = add_corner (m_points, 0.0);
  } else {
    m_points.back () = p;
  }
}

//  Returns true if there are new bends before the last point
bool
PathService::constrain_path ()
{
  m_corner = false;
  m_shown_last = std::make_pair (m_last, m_last);
  update_width ();
  if (route_path ()) {
    return true;
  }
  const db::DPoint start = m_points.front ();
  const bool first = can_constrain_first () && trans () * start != trans () * m_points.back ();
  if (first) {
    // Remove cursor jitter before interpreting a perpendicular offset.
    db::DPoint axis = constrain_shape ("path-axis", m_points.back (), get_path ());
    if (trans () * axis != trans () * start) {
      m_points.back () = axis;
    }
  }
  //  Only the free end moves. The placed points stay where they were clicked or entered.
  if (m_keeps >= 0.0 && m_points.size () > 2) {
    m_corner = add_corner (m_points, m_keeps);
  }
  move_end (constrain_shape (first ? "path-first" : "path", m_points.back (), get_path ()));
  return m_corner;
}

void
PathService::preview_path ()
{
  //  Keep the rubber-band input unmodified between events. The next
  //  click/Enter must use the current mode, grid and connectivity.
  if (m_points.size () < 2 || editor_hooks ().empty ()) {
    update_via ();
    update_marker ();
    update_via_marker ();
    return;
  }
  const std::vector<db::DPoint> points = m_points;
  constrain_path ();
  if (m_placing_via) {
    refresh_via ();
    move_end (constrain_shape (via_tool ().c_str (), m_points.back (), get_path ()));
  }
  update_via ();
  update_marker ();
  update_via_marker ();
  m_points = points;
}

bool 
PathService::do_mouse_click (const db::DPoint &p)
{
  if (m_points.size () >= 1) {
    const std::vector<db::DPoint> points = m_points;
    if (can_constrain_first ()) {
      set_last_point (p);
    }
    if (m_placing_via) {
      if (place_via ()) {
        m_redo.clear ();
      } else {
        reject_click ();
      }
      return false;
    }
    const bool routed = constrain_path ();
    if (veto_point ("path", get_path ())) {
      m_points = points;
      finish_shape (false);
      reject_click ();
      return false;
    }
    //  The next segment starts empty until the pointer moves. The raw position
    //  is off the wire when the click was projected on an axis or corrected.
    //  Enter would add that difference as a bend that no preview has shown.
    const db::DPoint next = m_points.back ();
    if (routed) {
      m_routed_clicks.push_back (RoutedClick { m_points.size () + 1, points, m_last, m_before_click });
    }
    m_redo.clear ();
    m_before_click = m_last;
    m_last = m_points.back ();
    m_points.push_back (db::DPoint ());
    set_last_point (next);
  }
  return false;
}

void
PathService::do_delete ()
{
  stop_via ();

  if (m_points.size () > 2) {
    m_redo.push_back (redo_step_of_points (false));
  }

  if (restore_routed_click ()) {

    set_last_point (mouse_pos ());
    preview_path ();

  } else if (m_points.size () > 2) {

    m_points.erase (m_points.end () - 2);
    if (can_constrain_first ()) {
      // Undo the adjustment along with the fixed endpoint. The pointer
      // may have moved, or the user may have disabled corrections.
      m_last = m_points.front () = m_start;
      set_last_point (mouse_pos ());
      preview_path ();
      return;
    }
    m_last = m_points.end()[-2];
    m_before_click = m_points.size () > 2 ? m_points.end ()[-3] : m_last;
    if (m_keeps >= 0.0) {
      set_last_point (mouse_pos ());
      preview_path ();
      return;
    }

    update_width ();
    update_via ();
    update_marker ();

  } else if (! m_previous_segments.empty ()) {

    const bool wire = ! m_previous_segments.back ().path_shape.is_null ();
    const std::vector<db::DPoint> placed = m_previous_segments.back ().placed;
    pop_segment ();
    if (wire) {
      m_redo.push_back (redo_step_of_points (true));
      m_redo.back ().placed = placed;
    } else {
      m_redo.clear ();
    }

  } else {

    //  Only the start is left. The next step back gives up the drawing, but
    //  never reaches what was in the layout before.
    edit_cancel ();

  }

}

PathService::RedoStep
PathService::redo_step_of_points (bool via) const
{
  return RedoStep { m_points, m_last, m_before_click, m_target, m_routed_clicks, via, m_via_def, m_via_dir, { } };
}

bool
PathService::can_redo_step () const
{
  return ! m_redo.empty ();
}

void
PathService::do_redo ()
{
  if (m_redo.empty ()) {
    return;
  }

  const RedoStep step = m_redo.back ();
  m_redo.pop_back ();

  stop_via ();
  m_points = step.points;
  m_last = step.last;
  m_before_click = step.before_click;
  m_target = step.target;
  m_routed_clicks = step.routed_clicks;
  m_keeps = keeps_points (m_points);

  if (step.via) {
    //  The via is checked and placed again. The way to it is not planned anew: that depends on where the pointer was.
    m_via_def = step.via_def;
    m_via_dir = step.via_dir;
    m_placing_via = true;
    if (! place_via (&step.placed)) {
      m_redo.push_back (step);
      return;
    }
  }

  set_last_point (mouse_pos ());
  preview_path ();
}

void
PathService::do_finish_edit (bool accept)
{
  if (accept && m_placing_via && ! place_via ()) {
    return;
  }

  const std::vector<db::DPoint> points = m_points;
  //  one point is reserved for the "current one" if accept is false
  if (! accept && ! m_points.empty ()) {
    m_points.pop_back ();
  }
  if (! m_previous_segments.empty () && (m_points.empty () || m_points.front ().equal (m_points.back ())) && m_points.size () <= 2) {
    //  The drawing ends with the via. There is no wire on the new layer.
    close_editor_hooks (false);
    join_segments ();
    m_width = m_configured_width;
    return;
  }
  if (m_points.size () < 2) {
    m_points = points;
    throw tl::Exception (tl::to_string (tr ("A path must have at least 2 points")));
  }

  bool vetoed = false;
  if (accept) {
    //  A click checks the bends supplied by a script. The Enter key does as well.
    vetoed = constrain_path () && veto_point ("path", get_path ());
  } else {
    update_width ();
  }
  const db::Path path = get_path ();

  //  A path under check stays at its first point where nothing legal can be drawn.
  //  Finishing it there ends the drawing without an invisible shape. A path shorter
  //  than half of its width is only the noise of the hand at that point.
  double length = 0.0;
  for (db::Path::iterator p = path.begin (), q = p; p != path.end (); q = p, ++p) {
    length += (*p - *q).double_length ();
  }
  if (combine_mode () == CM_Add && ! editor_hooks ().empty () && manager () && db::EditGuard::attached (manager ()) &&
      length < 0.5 * path.width ()) {
    close_editor_hooks (false);
    stop_via ();
    join_segments ();
    m_width = m_configured_width;
    return;
  }

  const db::Polygon poly = path_polygon (path);
  bool finished = finish_shape (! vetoed && (poly.is_empty () ? deliver_shape (path) : deliver_shape (poly)));
  m_width = m_configured_width;

  if (finished) {
    stop_via ();
    join_segments ();
  } else {
    //  Undo the input that was rejected: the click before the double click,
    //  or only the corrections made for the Enter key. Unlike do_delete, this
    //  must not update a via, which would be a new transaction.
    m_points = points;
    if (! accept && ! restore_routed_click ()) {
      //  An orthogonal segment or a correction may have moved the point before.
      m_points.erase (m_points.end () - 2);
      m_last = m_points.end () [-2] = m_before_click;
    }
    update_marker ();
  }
}

void
PathService::function (const std::string &name, const std::string &value)
{
  if (name == ShapeEditService::connection_function_name ()) {

    try {

      db::DVector dim;
      tl::from_string (value, dim);

      if (m_points.size () >= 2) {

        resume_editing ();
        const std::vector<db::DPoint> points = m_points;
        const db::DPoint last = shown_last ();
        const bool moved = trans () * last != trans () * m_last;
        if (moved) {
          m_points.end () [-2] = last;
        }
        bool corner = false;
        if (m_keeps >= 0.0) {
          //  From the placed point, with a corner if both numbers are there
          m_points.back () = last + dim;
          corner = add_corner (m_points, 0.0);
        } else {
          m_points.back () = m_points.end () [-2] + dim;
        }
        if (veto_point ("path", get_path ())) {
          m_points = points;
          finish_shape (false);
          return;
        }
        if (corner || moved) {
          m_routed_clicks.push_back (RoutedClick { m_points.size () + 1, points, m_last, m_before_click });
        }
        m_redo.clear ();
        m_before_click = m_last;
        m_last = m_target = m_points.back ();
        m_points.push_back (m_last);
        m_keeps = keeps_points (m_points);

        update_width ();
        update_via ();
        update_marker ();

      }

    } catch (...) {
    }

  }
}

db::Polygon
PathService::path_polygon (const db::Path &path)
{
  if (path.points () < 2 || combine_mode () != CM_Add || editor_hooks ().empty () ||
      ! manager () || manager ()->transacting () || ! db::EditGuard::attached (manager ())) {
    return db::Polygon ();
  }
  return request_path_polygon (editor_hooks (), path, trans ().inverted ());
}

void
PathService::update_marker ()
{
  // Keep the centerline for editing, but show and validate the same outline.
  const db::Path path = get_path ();
  const db::Polygon poly = path_polygon (path);
  lay::Marker *marker = dynamic_cast<lay::Marker *> (edit_marker ());
  if (marker) {

    const auto t = db::VCplxTrans (1.0 / layout ().dbu ()) * trans ().inverted ();
    if (poly.is_empty ()) {
      marker->set (path, t);
    } else {
      marker->set (poly, t);
    }

    if (m_points.size () >= 2) {
      //  What can be entered starts at the placed point
      db::DVector dim = m_points.back () - (m_keeps >= 0.0 ? shown_last () : m_points.end () [-2]);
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

  }

  //  call hooks with new shape
  if (! editor_hooks ().empty ()) {
    call_editor_hooks (editor_hooks (), &edt::EditorHooks::begin_new_shapes);
    try {
      if (poly.is_empty ()) {
        deliver_shape_to_hooks (path);
      } else {
        deliver_shape_to_hooks (poly);
      }
    } catch (...) {
      //  ignore exceptions
    }
    call_editor_hooks (editor_hooks (), &edt::EditorHooks::end_new_shapes);
  }
}

db::Path 
PathService::get_path (bool width_probe) const
{
  db::Path path;

  std::vector<db::Point> points_dbu;
  if (width_probe) {
    points_dbu.assign (2, trans () * m_points.front ());
  } else {
    points_dbu.reserve (m_points.size ());
    for (std::vector<db::DPoint>::const_iterator p = m_points.begin (); p != m_points.end (); ++p) {
      points_dbu.push_back (trans () * *p);
    }
  }

  path.width (trans ().ctrans (m_width));

  path.round (m_type == Round);
  if (m_type == Flush) {
    path.bgn_ext (0);
    path.end_ext (0);
  } else if (m_type == Square || m_type == Round) {
    path.bgn_ext (path.width () / 2);
    path.end_ext (path.width () / 2);
  } else {
    path.bgn_ext (trans ().ctrans (m_bgnext));
    path.end_ext (trans ().ctrans (m_endext));
  }
  path.assign (points_dbu.begin (), points_dbu.end ());

  return path;
}

void 
PathService::do_cancel_edit ()
{
  stop_via ();
  m_width = m_configured_width;
  close_editor_hooks (false);
}

bool 
PathService::selection_applies (const lay::ObjectInstPath &sel) const
{
  return !sel.is_cell_inst () && sel.shape ().is_path ();
}

void
PathService::via (int dir)
{
//  see TODO below
#if defined(HAVE_QT)
  if (combine_mode () != CM_Add) {
    throw tl::Exception (tl::to_string (tr ("Vias are only available in 'Add' combination mode")));
  }

  if (editing ()) {
    resume_editing ();
    toggle_via (dir);
  } else {
    via_initial (dir);
  }
#endif
}

db::LayerProperties
PathService::get_layer_for_via (unsigned int cv_index)
{
#if defined(HAVE_QT)
  const lay::CellView &cv = view ()->cellview (cv_index);
  if (! cv.is_valid ()) {
    return db::LayerProperties ();
  }

  std::vector<db::SelectedViaDefinition> via_defs = db::get_via_definitions (cv->layout ().technology_name ());

  std::set<db::LayerProperties, db::LPLogicalLessFunc> lp_filter;
  for (auto vd = via_defs.begin (); vd != via_defs.end (); ++vd) {
    lp_filter.insert (vd->via_type.bottom);
    lp_filter.insert (vd->via_type.top);
  }

  lay::LayerPropertiesConstIterator iter;
  iter = edt::popup_tap_layer_menu (view (), &lp_filter, cv_index);
  if (iter.at_end ()) {
    return db::LayerProperties ();
  }

  return cv->layout ().get_properties (iter->layer_index ());
#else
  return db::LayerProperties ();
#endif
}

bool
PathService::get_via_for (const db::LayerProperties &lp, unsigned int cv_index, int dir, db::SelectedViaDefinition &via_def)
{
  const lay::CellView &cv = view ()->cellview (cv_index);
  if (! cv.is_valid ()) {
    return false;
  }

  std::vector<db::SelectedViaDefinition> via_defs = db::find_via_definitions_for (cv->layout ().technology_name (), lp, dir);

  if (via_defs.size () == 0) {

    return false;

  } else if (via_defs.size () == 1) {

    via_def = via_defs.front ();

  } else if (via_defs.size () > 1) {

#if defined(HAVE_QT)
    //  present a menu with the available vias.
    //  TODO: what to do here in Qt-less case?

    QWidget *view_widget = lay::widget_from_view (view ());
    if (! view_widget) {
      return false;
    }

    std::unique_ptr<QMenu> menu (new QMenu (view_widget));
    menu->show ();

    db::DPoint mp_local = view ()->canvas ()->mouse_position ();
    QPoint mp = view ()->canvas ()->widget ()->mapToGlobal (QPoint (mp_local.x (), mp_local.y ()));

    for (auto i = via_defs.begin (); i != via_defs.end (); ++i) {
      QAction *a = menu->addAction (tl::to_qstring (i->via_type.description.empty () ? i->via_type.name : i->via_type.description));
      a->setData (int (i - via_defs.begin ()));
    }

    QAction *action = menu->exec (mp);
    if (! action) {
      return false;
    }

    via_def = via_defs [action->data ().toInt ()];
#endif

  }

  return true;
}

db::Instance
PathService::make_via (const db::SelectedViaDefinition &via_def, double w_bottom, double h_bottom, double w_top, double h_top, const db::DPoint &via_pos)
{
  if (! via_def.via_type.cut.is_null ()) {
    lay::set_or_request_current_layer (view (), via_def.via_type.cut, cv_index (), false /*don't make current*/);
  }

  std::map<std::string, tl::Variant> params;
  params.insert (std::make_pair ("via", tl::Variant (via_def.via_type.name)));
  params.insert (std::make_pair ("w_bottom", tl::Variant (w_bottom)));
  params.insert (std::make_pair ("w_top", tl::Variant (w_top)));
  params.insert (std::make_pair ("h_bottom", tl::Variant (h_bottom)));
  params.insert (std::make_pair ("h_top", tl::Variant (h_top)));

  auto via_lib_cell = via_def.lib->layout ().get_pcell_variant_dict (via_def.pcell, params);
  auto via_cell = layout ().get_lib_proxy (via_def.lib, via_lib_cell);

  return cell ().insert (db::CellInstArray (db::CellInst (via_cell), db::Trans (trans () * via_pos - db::Point ())));
}

void
PathService::via_initial (int dir)
{
  if (! mouse_in_view ()) {
    return;
  }

  //  compute search box
  double l = catch_distance ();
  db::DPoint pos = mouse_pos ();
  db::DBox search_box = db::DBox (pos, pos).enlarged (db::DVector (l, l));

  lay::ShapeFinder finder (true, false, db::ShapeIterator::Regions);

  //  go through all visible layers of all cellviews
  finder.find (view (), search_box);

  //  collect the founds from the finder
  lay::ShapeFinder::iterator r = finder.begin ();
  if (r == finder.end ()) {
    return;
  }

  //  the first found provides the cellview index
  int cv_index = r->cv_index ();

  db::LayerProperties lp = get_layer_for_via (cv_index);
  if (lp.is_null ()) {
    return;
  }

  db::SelectedViaDefinition via_def;
  if (! get_via_for (lp, cv_index, dir, via_def)) {
    return;
  }

  set_layer (lp, cv_index);

  {
    //  Check the landing before anything is changed
    const std::string tool = "path-via:" + via_def.via_type.name;
    const db::DPoint pp = snap2 (pos);
    m_previous_segments.clear ();
    m_points.assign (2, pp);
    open_editor_hooks ();
    m_points.assign (2, constrain_shape (tool.c_str (), pp, get_path ()));
    const bool vetoed = veto_point (tool.c_str (), get_path ());
    close_editor_hooks (false);
    if (vetoed) {
      m_points.clear ();
      return;
    }
    pos = m_points.back ();
  }

  bool is_bottom = via_def.via_type.bottom.log_equal (lp);
  db::LayerProperties lp_new = is_bottom ? via_def.via_type.top : via_def.via_type.bottom;

  {
    db::Transaction transaction (manager (), tl::to_string (tr ("Create path segment")));

    change_edit_layer (lp_new);
    begin_edit (pos);

    //  create the via cell
    //  (using 0.0 for all dimensions to indicate "place here")
    db::Instance via_instance = make_via (via_def, 0.0, 0.0, 0.0, 0.0, m_last);

    push_segment (db::Shape (), via_instance, via_def.via_type, transaction.id ());

    if (! commit_shapes (transaction)) {
      m_previous_segments.clear ();
      change_edit_layer (lp);
      edit_cancel ();
      return;
    }
  }

  // begin_edit could not query the width inside the via transaction.
  update_width ();
  update_marker ();
}

void
PathService::compute_via_wh (double &w, double &h, const db::DVector &dwire, double var_ext, double grid)
{
  w = 0.0, h = 0.0;

  if (m_type == Round) {

    //  a square sitting in the circle at the end
    w = h = sqrt (0.5) * m_width;

  } else {

    double ext = 0.0;
    if (m_type == Square) {
      ext = m_width * 0.5;
    } else if (m_type == Variable) {
      ext = var_ext;
    }

    double vl = dwire.length ();

    if (vl < db::epsilon || ext < -db::epsilon) {

      //  no specific dimension

    } else if (ext < db::epsilon) {

      //  a rectangle enclosing the flush end edge
      db::DVector l = dwire * (m_width / vl);
      w = std::abs (l.y ());
      h = std::abs (l.x ());

    } else if (std::fabs (dwire.x ()) < db::epsilon) {

      //  vertical path
      w = m_width;
      h = ext * 2.0;

    } else if (std::fabs (dwire.y ()) < db::epsilon) {

      //  horizontal path
      h = m_width;
      w = ext * 2.0;

    } else {

      //  compute dimension of max. inscribed box

      db::DVector v = db::DVector (std::abs (dwire.x ()) / vl, std::abs (dwire.y ()) / vl);

      double e = ext, en = m_width * 0.5;

      bool swap_xy = false;
      if (e > en) {
        std::swap (e, en);
        v = db::DVector (v.y (), v.x ());
        swap_xy = true;
      }

      double vd = v.y () * v.y () - v.x () * v.x ();
      double vp = v.x () * v.y ();

      double l = e * 0.5 * vd / vp;

      if (std::abs (vd) > db::epsilon) {
        double l1 = (en - 2 * e * vp) / vd;
        double l2 = (-en - 2 * e * vp) / vd;
        l = std::max (l, std::min (l1, l2));
        l = std::min (l, std::max (l1, l2));
      }

      db::DVector a = v * e + db::DVector (v.y (), -v.x ()) * l;
      w = a.x () * 2.0;
      h = a.y () * 2.0;

      if (swap_xy) {
        std::swap (w, h);
      }

    }

  }

  //  round to grid or DBU

  if (grid < db::epsilon) {
    grid = layout ().dbu ();
  }

  w = floor (w / grid + db::epsilon) * grid;
  h = floor (h / grid + db::epsilon) * grid;
}

std::string
PathService::via_tool () const
{
  return "path-via:" + m_via_def.via_type.name;
}

//  The number of cuts can change while the via follows the pointer. With a
//  choice of several vias the one from the menu stays.
void
PathService::refresh_via ()
{
  const auto via_defs = db::find_via_definitions_for (layout ().technology_name (), layout ().get_properties (layer ()), m_via_dir);
  if (via_defs.size () == 1) {
    m_via_def = via_defs.front ();
  }
}

//  Nothing is changed before the click. The same key takes the via away again.
void
PathService::toggle_via (int dir)
{
  if (m_points.size () < 2) {
    return;
  }

  if (m_placing_via && (dir == 0 || dir == m_via_dir)) {
    stop_via ();
  } else {
    db::SelectedViaDefinition via_def;
    if (! get_via_for (layout ().get_properties (layer ()), cv_index (), dir, via_def)) {
      return;
    }
    m_via_def = via_def;
    m_via_dir = dir;
    m_placing_via = true;
  }

  preview_path ();
}

void
PathService::stop_via ()
{
  m_placing_via = false;
  m_via_markers.clear ();
}

std::map<std::string, tl::Variant>
PathService::via_parameters (const db::DVector &dwire)
{
  const bool is_bottom = m_via_def.via_type.bottom.log_equal (layout ().get_properties (layer ()));

  double w = 0.0, h = 0.0;
  compute_via_wh (w, h, dwire, m_endext, is_bottom ? m_via_def.via_type.bottom_grid : m_via_def.via_type.top_grid);

  std::map<std::string, tl::Variant> params;
  params.insert (std::make_pair ("via", tl::Variant (m_via_def.via_type.name)));
  params.insert (std::make_pair ("w_bottom", tl::Variant (is_bottom ? w : 0.0)));
  params.insert (std::make_pair ("h_bottom", tl::Variant (is_bottom ? h : 0.0)));
  params.insert (std::make_pair ("w_top", tl::Variant (is_bottom ? 0.0 : w)));
  params.insert (std::make_pair ("h_top", tl::Variant (is_bottom ? 0.0 : h)));
  return params;
}

//  Shows the metal and the cuts of the via at the end of the wire, taken from
//  the library. The layout itself stays as it is.
void
PathService::update_via_marker ()
{
  m_via_markers.clear ();
  if (! m_placing_via || m_points.size () < 2 || ! m_via_def.lib) {
    return;
  }

  db::Layout &lib_layout = m_via_def.lib->layout ();
  const db::cell_index_type ci = lib_layout.get_pcell_variant_dict (m_via_def.pcell, via_parameters (m_points.back () - m_points.end () [-2]));
  const db::Point at = trans () * m_points.back ();
  const db::ICplxTrans place = db::ICplxTrans (db::Trans (at - db::Point ())) * db::ICplxTrans (lib_layout.dbu () / layout ().dbu ());
  const auto t = db::VCplxTrans (1.0 / layout ().dbu ()) * trans ().inverted ();

  for (unsigned int l = 0; l < lib_layout.layers (); ++l) {
    if (! lib_layout.is_valid_layer (l)) {
      continue;
    }
    lay::LayerPropertiesConstIterator lay_iter = view ()->find_layer (cv_index (), lib_layout.get_properties (l));
    for (db::RecursiveShapeIterator s (lib_layout, lib_layout.cell (ci), l); ! s.at_end (); ++s) {
      db::Polygon poly;
      if (! s->polygon (poly)) {
        continue;
      }
      std::unique_ptr<lay::Marker> marker (new lay::Marker (view (), cv_index ()));
      marker->set (poly.transformed (place * s.trans ()), t);
      if (! lay_iter.is_null () && ! lay_iter.at_end ()) {
        marker->set_color (tl::Color (lay_iter->eff_frame_color (true)));
        marker->set_dither_pattern (lay_iter->eff_dither_pattern (true));
      }
      m_via_markers.push_back (std::move (marker));
    }
  }
}

//  One Undo after the end takes back the whole drawing
void
PathService::join_segments ()
{
  if (manager () && ! manager ()->transacting ()) {
    db::Manager::transaction_id_t last = manager ()->transaction_id_for_undo ();
    for (auto ps = m_previous_segments.rbegin (); ps != m_previous_segments.rend (); ++ps) {
      if (ps->transaction_id != last) {
        last = manager ()->join_undo (ps->transaction_id, last);
      }
    }
  }
  m_previous_segments.clear ();
}

//  Returns false if the via was refused. Then nothing has changed.
//  "placed" is the wire of an earlier click, which Redo repeats.
bool
PathService::place_via (const std::vector<db::DPoint> *placed)
{
  refresh_via ();
  const db::SelectedViaDefinition via_def = m_via_def;
  const db::LayerProperties lp = layout ().get_properties (layer ());

  const std::vector<db::DPoint> points = m_points;
  const std::string tool = via_tool ();
  bool routed = true;
  if (placed) {
    update_width ();
    m_points = *placed;
  } else {
    routed = constrain_path ();
    move_end (constrain_shape (tool.c_str (), m_points.back (), get_path ()));
  }

  //  Check the wire together with the via before anything is changed
  if (veto_point (tool.c_str (), get_path ())) {
    m_points = points;
    finish_shape (false);
    update_marker ();
    return false;
  }

  commit_recent ();
  const double configured_width = m_configured_width;

  bool is_bottom = via_def.via_type.bottom.log_equal (lp);
  db::LayerProperties lp_new = is_bottom ? via_def.via_type.top : via_def.via_type.bottom;

  //  compute the via parameters

  db::DVector dwire = m_points.back () - m_points [m_points.size () - 2];

  double w = 0.0, h = 0.0;
  compute_via_wh (w, h, dwire, m_endext, is_bottom ? via_def.via_type.bottom_grid : via_def.via_type.top_grid);

  double w_bottom = 0.0, h_bottom = 0.0, w_top = 0.0, h_top = 0.0;
  (is_bottom ? w_bottom : w_top) = w;
  (is_bottom ? h_bottom : h_top) = h;

  //  create the path and via

  db::DPoint via_pos = m_points.back ();

  {
    const db::Path path = get_path ();
    const db::Polygon poly = path_polygon (path);
    db::Transaction transaction (manager (), tl::to_string (tr ("Create path segment")));

    db::Shapes &shapes = cell ().shapes (layer ());
    db::Shape path_shape = poly.is_empty () ? shapes.insert (path) : shapes.insert (poly);
    db::Instance via_instance = make_via (via_def, w_bottom, h_bottom, w_top, h_top, via_pos);

    push_segment (path_shape, via_instance, via_def.via_type, transaction.id ());
    // Popping the via must restore the raw segment, so a new constraint
    // is never applied to an already corrected endpoint.
    if (routed || (m_previous_segments.size () == 1 && m_points.size () == 2)) {
      m_previous_segments.back ().points = points;
    }

    change_edit_layer (lp_new);

    if (! commit_shapes (transaction)) {
      //  The path and the via are gone. Continue from the points before.
      m_previous_segments.pop_back ();
      m_points = points;
      change_edit_layer (lp);
      finish_shape (false);
      update_marker ();
      return false;
    }
  }

  stop_via ();
  m_points.clear ();
  m_points.push_back (via_pos);
  m_points.push_back (via_pos);
  m_last = m_target = m_before_click = m_points.back ();
  m_routed_clicks.clear ();

  inherit_width (configured_width);
  update_via ();
  update_marker ();
  return true;
}

void
PathService::update_via ()
{
  if (! editing () || m_points.size () < 2) {
    return;
  }

  if (m_previous_segments.empty () || m_previous_segments.back ().via_instance.is_null ()) {
    return;
  }

  PathSegment &ps = m_previous_segments.back ();

  if (! ps.via_instance.instances ()) {
    return;
  }

  db::Cell *via_parent_cell = ps.via_instance.instances ()->cell ();

  //  Compute the parameters to change

  db::LayerProperties lp = layout ().get_properties (layer ());
  bool is_bottom = ps.via_type.bottom.log_equal (lp);

  double w = 0.0, h = 0.0;
  compute_via_wh (w, h, m_points [1] - m_points [0], m_bgnext, is_bottom ? ps.via_type.bottom_grid : ps.via_type.top_grid);

  std::map<std::string, tl::Variant> params;

  if (is_bottom) {
    params.insert (std::make_pair ("w_bottom", tl::Variant (w)));
    params.insert (std::make_pair ("h_bottom", tl::Variant (h)));
  } else {
    params.insert (std::make_pair ("w_top", tl::Variant (w)));
    params.insert (std::make_pair ("h_top", tl::Variant (h)));
  }

  //  change the via PCell
  const auto previous_cell = ps.via_instance.cell_index ();
  const db::CellInstArray previous = ps.via_instance.cell_inst ();
  const bool standalone = manager () && ! manager ()->transacting ();
  bool changed = false;

  {
    db::Transaction transaction (standalone ? manager () : 0, std::string (), ps.transaction_id);
    ps.via_instance = via_parent_cell->change_pcell_parameters (ps.via_instance, params);

    changed = ps.via_instance.cell_index () != previous_cell;

    layout ().cleanup ();

    if (standalone && ! commit_shapes (transaction)) {
      //  The guard refused the change. The rollback has created the previous
      //  via again, so the reference to it is not valid any more.
      ps.via_instance = db::Instance ();
      for (db::Cell::const_iterator i = via_parent_cell->begin (); ! i.at_end (); ++i) {
        if (i->cell_inst () == previous) {
          ps.via_instance = *i;
          break;
        }
      }
    }
  }

  // Replacing a via variant can signal a cellview change and invalidate
  // the active preview, also when the guard has put the previous one back.
  // Restore its layer before delivering the marker.
  if (! editor_hooks ().empty () && changed) {
    close_editor_hooks (false);
    open_editor_hooks ();
  }
}

void
PathService::push_segment (const db::Shape &shape, const db::Instance &instance, const db::ViaType &via_type, db::Manager::transaction_id_t transaction_id)
{
  m_previous_segments.push_back (PathSegment ());

  PathSegment &ps = m_previous_segments.back ();
  ps.points = ps.placed = m_points;
  ps.last_point = m_last;
  ps.target = m_target;
  ps.routed_clicks = m_routed_clicks;
  ps.path_shape = shape;
  ps.via_instance = instance;
  ps.via_type = via_type;
  ps.via_def = m_via_def;
  ps.via_dir = m_via_dir;
  ps.layer = layout ().get_properties (layer ());
  ps.cv_index = cv_index ();
  ps.transaction_id = transaction_id;

  static std::string path_config_keys [] = {
    cfg_edit_path_width,
    cfg_edit_path_ext_var_begin,
    cfg_edit_path_ext_var_end,
    cfg_edit_path_ext_type
  };

  for (unsigned int i = 0; i < sizeof (path_config_keys) / sizeof (path_config_keys[0]); ++i) {
    ps.config.push_back (std::make_pair (path_config_keys [i], std::string ()));
    dispatcher ()->config_get (ps.config.back ().first, ps.config.back ().second);
  }
}

void
PathService::pop_segment ()
{
  PathSegment ps = m_previous_segments.back ();
  m_previous_segments.pop_back ();

  if (manager () && manager ()->transaction_id_for_undo () == ps.transaction_id) {

    //  should remove shape and via instance
    manager ()->undo ();

    //  empties the undo queue, so we don't keep objects there and spoil subsequent "update_via" actions
    //  TODO: is there a better way to do this?
    manager ()->transaction (std::string ());
    manager ()->cancel ();

  } else {

    //  fallback without using undo
    db::Transaction transaction (manager (), tl::to_string (tr ("Undo path segment")));

    if (! ps.path_shape.is_null () && ps.path_shape.shapes ()) {
      ps.path_shape.shapes ()->erase_shape (ps.path_shape);
    }

    if (! ps.via_instance.is_null () && ps.via_instance.instances ()) {
      ps.via_instance.instances ()->erase (ps.via_instance);
    }

  }

  // set_layer restores the selection silently. Rebind the hooks so that
  // the restored segment is checked against its own layer again.
  close_editor_hooks (false);
  set_layer (ps.layer, ps.cv_index);
  open_editor_hooks ();

  m_points = ps.points;
  m_last = ps.last_point;
  m_target = ps.target;
  m_routed_clicks = ps.routed_clicks;

  for (auto i = ps.config.begin (); i != ps.config.end (); ++i) {
    dispatcher ()->config_set (i->first, i->second);
  }

  //  avoids update_via() which might spoil the via we just recovered
  m_needs_update = false;
  dispatcher ()->config_end ();

  //  As in KiCad, the via is at the end of the wire again and can be placed
  //  elsewhere or taken away.
  if (! ps.path_shape.is_null ()) {
    m_via_def = ps.via_def;
    m_via_dir = ps.via_dir;
    m_placing_via = true;
  }

  m_keeps = keeps_points (m_points);
  if (can_constrain_first () || m_placing_via) {
    preview_path ();
  } else {
    update_width ();
    update_marker ();
  }
}

bool 
PathService::configure (const std::string &name, const std::string &value)
{
  auto tb = toolbox_widget ();
  if (tb) {
    tb->configure (name, value);
  }

  if (name == cfg_edit_path_width) {
    tl::from_string (value, m_configured_width);
    m_width = m_configured_width;
    m_needs_update = true;
    return true; // taken
  }

  if (name == cfg_edit_path_ext_var_begin) {
    tl::from_string (value, m_bgnext);
    m_needs_update = true;
    return true; // taken
  }

  if (name == cfg_edit_path_ext_var_end) {
    tl::from_string (value, m_endext);
    m_needs_update = true;
    return true; // taken
  }

  if (name == cfg_edit_path_ext_type) {
    m_type = Flush;
    if (value == "square") {
      m_type = Square;
    } else if (value == "round") {
      m_type = Round;
    } else if (value == "variable") {
      m_type = Variable;
    }
    m_needs_update = true;
    return true; // taken
  }

  return ShapeEditService::configure (name, value);
}

void 
PathService::config_finalize ()
{
  if (m_needs_update) {
    update_width ();
    update_via ();
    update_marker ();
    m_needs_update = false;
  }

  ShapeEditService::config_finalize ();
}

} // namespace edt
