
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


#ifndef HDR_edtShapeService
#define HDR_edtShapeService

#include "edtService.h"
#include "edtEditorHooks.h"

namespace db { class EdgeProcessor; }

namespace edt
{

//  Optional script callbacks, without changing the EditorHooks vtable.
bool wants_shape_veto (EditorHooks *hook);
bool request_shape_veto (EditorHooks *hook, lay::CellViewRef &cv, unsigned int layer,
                         const std::vector<db::Shape> &removed, const std::vector<db::Shape> &added);

//  Native Boolean result for a temporary editor shape. Only scratch is written.
std::vector<db::Shape> preview_boolean (const db::Shapes &background, const db::Polygon &poly,
                                        const std::string &mode, db::Shapes &scratch);

//  Properties shared by all original shapes contributing area to the output.
db::properties_id_type merged_properties (db::EdgeProcessor &ep, const db::Polygon &output, const std::vector<db::Shape> &sources);

/**
 *  @brief Implementation of the edt::Service for generic shape editing
 */
class ShapeEditService
  : public edt::Service
{
public:
  static const char *connection_configure_name ();
  static const char *connection_function_name ();

  ShapeEditService (db::Manager *manager, lay::LayoutViewBase *view, db::ShapeIterator::flags_type shape_types);
  
protected:
  void get_edit_layer ();
  void change_edit_layer (const db::LayerProperties &lp);

  const db::VCplxTrans &trans () const { return m_trans; }
  unsigned int layer () const          { return m_layer; }
  unsigned int cv_index () const       { return m_cv_index; }
  db::Cell &cell () const              { return *mp_cell; }
  db::Layout &layout () const          { return *mp_layout; }

  virtual void do_mouse_move_inactive (const db::DPoint &p);
  virtual void tap (const db::DPoint &initial);

  virtual bool configure (const std::string &name, const std::string &value);
  virtual void activated ();
  virtual void do_resume_edit ();

protected:
  std::pair <bool, db::DPoint> interpolate (const db::DPoint &m, const db::DPoint &o, const db::DPoint &p) const;
  //  Does a script keep the points where the user has placed them? An orthogonal drawing then turns at the last one
  //  instead of moving it. "points" ends with the last placed point and the pointer. Returns the distance in which
  //  the pointer counts as on the axis of the last placed point, or a negative value. "apart" receives the
  //  distance by which another direction has to be closer to win. The answer is negative below "least" points.
  double keeps_points (const std::vector<db::DPoint> &points, double *apart = 0, size_t least = 3);
  //  Adds the corner between the last placed point and the pointer. Returns false if the way is straight.
  static bool add_corner (std::vector<db::DPoint> &points, double tolerance);
  bool deliver_shape (const db::Polygon &poly);
  bool deliver_shape (const db::Path &path);
  bool deliver_shape (const db::Box &box);
  void deliver_shape (const db::Point &point);
  //  Closes the transaction. A guard can refuse it: the manager has rolled it back then and this returns false.
  //  Anything created by the transaction is gone in that case. An empty transaction counts as accepted.
  bool commit_shapes (db::Transaction &transaction);
  //  Ends the hook session. Keeps the edit operation open and returns false if the shape was rejected.
  bool finish_shape (bool delivered);
  void set_layer (const db::LayerProperties &lp, unsigned int cv_index);
  void open_editor_hooks ();
  template <class Shape>
  void deliver_shape_to_hooks (const Shape &shape);
  template <class Shape>
  db::DPoint constrain_shape (const char *tool, const db::DPoint &target, const Shape &shape, const db::DPoint *previous = 0);
  //  Asks before a click fixes the last point of this shape
  template <class Shape>
  bool veto_point (const char *tool, const Shape &shape);
  void close_editor_hooks (bool with_commit);
  combine_mode_type combine_mode () const { return m_combine_mode; }
  virtual void config_recent_for_layer (const db::LayerProperties &lp, int cv_index);

  const tl::weak_collection<edt::EditorHooks> &editor_hooks ()
  {
    return m_editor_hooks;
  }

private:
  db::VCplxTrans m_trans;
  unsigned int m_layer;
  unsigned int m_cv_index;
  db::Cell *mp_cell;
  db::Layout *mp_layout;
  combine_mode_type m_combine_mode;
  tl::weak_collection<edt::EditorHooks> m_editor_hooks;
  bool m_update_edit_layer_enabled;
  bool m_shape_rolled_back = false;

  template <class Insert>
  bool veto_shapes (const std::vector<db::Shape> &removed, const Insert &insert);
  void update_edit_layer (const lay::LayerPropertiesConstIterator &iter);
};

}

#endif

