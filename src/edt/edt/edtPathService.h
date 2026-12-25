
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


#ifndef HDR_edtPathService
#define HDR_edtPathService

#include "edtShapeService.h"
#include "dbVia.h"

#include <map>
#include <memory>

namespace edt
{

// Optional script hook. An empty result preserves the native path.
db::Polygon request_path_polygon (const tl::weak_collection<EditorHooks> &hooks,
                                  const db::Path &path, const db::CplxTrans &view_trans);

// Optional script hook. An empty result keeps the straight segment to the pointer.
db::Path request_path_route (const tl::weak_collection<EditorHooks> &hooks,
                             const db::Path &path, const db::CplxTrans &view_trans);

/**
 *  @brief Implementation of edt::Service for path editing
 */
class PathService
  : public ShapeEditService
{
public:
  PathService (db::Manager *manager, lay::LayoutViewBase *view);
  ~PathService ();
  
#if defined(HAVE_QT)
  virtual std::vector<lay::PropertiesPage *> properties_pages (db::Manager *manager, QWidget *parent);
#endif
  virtual void do_begin_edit (const db::DPoint &p);
  virtual void do_mouse_move (const db::DPoint &p);
  virtual bool do_mouse_click (const db::DPoint &p);
  virtual void do_mouse_move_inactive (const db::DPoint &p);
  virtual void do_delete ();
  virtual void do_redo ();
  virtual bool can_redo_step () const;
  virtual void do_finish_edit (bool accept);
  virtual void do_cancel_edit ();
  virtual bool do_activated ();
  virtual void via (int dir);
  virtual bool selection_applies (const lay::ObjectInstPath &sel) const;
  virtual void function (const std::string &name, const std::string &value);

protected:
  bool configure (const std::string &name, const std::string &value);
  void config_finalize ();
  void config_recent_for_layer (const db::LayerProperties &lp, int cv_index);

private:
  //  The state before a click that added several points at once
  struct RoutedClick
  {
    size_t size;
    std::vector<db::DPoint> points;
    db::DPoint last, before_click;
  };

  //  What do_delete has taken back
  struct RedoStep
  {
    std::vector<db::DPoint> points;
    db::DPoint last, before_click, target;
    std::vector<RoutedClick> routed_clicks;
    bool via;  //  The step placed this via at the last point
    db::SelectedViaDefinition via_def;
    int via_dir;
    std::vector<db::DPoint> placed;  //  The wire as it was placed with the via
  };

  struct PathSegment
  {
    PathSegment () : cv_index (0), via_dir (0), transaction_id (0) { }

    db::LayerProperties layer;
    int cv_index;
    std::list<std::pair<std::string, std::string> > config;
    std::vector<db::DPoint> points;
    db::DPoint last_point;
    db::DPoint target;  //  the pointer that placed the via
    std::vector<db::DPoint> placed;  //  what was drawn, "points" is the input
    std::vector<RoutedClick> routed_clicks;
    db::Shape path_shape;
    db::Instance via_instance;
    db::ViaType via_type;
    db::SelectedViaDefinition via_def;
    int via_dir;
    db::Manager::transaction_id_t transaction_id;
  };

  std::vector<db::DPoint> m_points;
  double m_configured_width, m_width, m_min_width, m_bgnext, m_endext;
  enum { Flush = 0, Square, Variable, Round } m_type;
  bool m_needs_update;
  db::DPoint m_start, m_last;
  db::DPoint m_before_click;  //  "m_last" before the latest click
  double m_keeps;  //  See keeps_points
  bool m_corner;  //  constrain_path has added a corner before the last point
  db::DPoint m_target;  //  the pointer before angle constraints
  std::pair<db::DPoint, db::DPoint> m_shown_last;  //  "m_last" and where the preview shows it, see route_path
  std::vector<RoutedClick> m_routed_clicks;
  std::list<PathSegment> m_previous_segments;
  std::vector<RedoStep> m_redo;
  //  The via at the pointer, which the next click places
  bool m_placing_via;
  int m_via_dir;
  db::SelectedViaDefinition m_via_def;
  std::vector<std::unique_ptr<lay::Marker> > m_via_markers;

  void update_marker ();
  void update_width ();
  void inherit_width (double width);
  bool can_constrain_first ();
  bool constrain_path ();
  void move_end (const db::DPoint &p);
  bool route_path ();
  const db::DPoint &shown_last () const;
  bool restore_routed_click ();
  void preview_path ();
  db::Path get_path (bool width_probe = false) const;
  db::Polygon path_polygon (const db::Path &path);
  void set_last_point (const db::DPoint &p);
  void update_via ();
  void compute_via_wh (double &w, double &h, const db::DVector &dwire, double var_ext, double grid);
  db::Instance make_via (const db::SelectedViaDefinition &via_def, double w_bottom, double h_bottom, double w_top, double h_top, const db::DPoint &via_pos);
  void via_initial (int dir);
  std::string via_tool () const;
  void refresh_via ();
  void toggle_via (int dir);
  void stop_via ();
  bool place_via (const std::vector<db::DPoint> *placed = 0);
  void update_via_marker ();
  void join_segments ();
  std::map<std::string, tl::Variant> via_parameters (const db::DVector &dwire);
  bool get_via_for (const db::LayerProperties &lp, unsigned int cv_index, int dir, db::SelectedViaDefinition &via_def);
  db::LayerProperties get_layer_for_via (unsigned int cv_index);
  void push_segment (const db::Shape &shape, const db::Instance &instance, const db::ViaType &via_type, db::Manager::transaction_id_t transaction_id);
  void pop_segment ();
  RedoStep redo_step_of_points (bool via) const;
};

}

#endif

