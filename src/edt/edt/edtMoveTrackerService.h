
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

#ifndef HDR_edtMoveTrackerService
#define HDR_edtMoveTrackerService

#include "edtCommon.h"

#include "layEditorServiceBase.h"
#include "layMove.h"
#include "edtEditorHooks.h"

namespace edt {

// Optional script callback, without extending the EditorHooks vtable.
bool wants_move_veto (EditorHooks *hook);
bool request_move_veto (EditorHooks *hook, const std::string &tool);
bool request_binding_veto (EditorHooks *hook, lay::CellViewRef &cv, const std::vector<int> &layers, const std::vector<db::properties_id_type> &ids);
bool wants_delete_veto (EditorHooks *hook);
bool request_delete_veto (EditorHooks *hook, const std::vector<lay::ObjectInstPath> &objects);

/**
 *  @brief A service tracking move commands a forwarding them to the editor hooks
 */

class EDT_PUBLIC MoveTrackerService
  : public lay::EditorServiceBase
{
public: 
  /**
   *  @brief The constructor
   */
  MoveTrackerService (lay::LayoutViewBase *view);

  /**
   *  @brief The destructor
   */
  ~MoveTrackerService ();

  /**
   *  @brief Begin a "move" operation
   */
  virtual bool begin_move (lay::Editable::MoveMode mode, const db::DPoint &p, lay::angle_constraint_type ac);

  /**
   *  @brief Continue a "move" operation
   */
  virtual void move (const db::DPoint &p, lay::angle_constraint_type ac);

  /**
   *  @brief Transform during a move operation
   */
  virtual void move_transform (const db::DPoint &p, db::DFTrans tr, lay::angle_constraint_type ac);

  /**
   *  @brief Terminate a "move" operation
   */
  virtual void end_move (const db::DPoint &p, lay::angle_constraint_type ac);

  /**
   *  @brief Terminate a "move" operation with compulsory move vector
   */
  virtual void end_move (const db::DVector &v);

  /**
   *  @brief Access to the view object
   */
  lay::LayoutViewBase *view () const
  {
    tl_assert (mp_view != 0);
    return mp_view;
  }

  /**
   *  @brief Cancel any edit operations (such as move)
   */
  virtual void edit_cancel ();

  bool preflight (lay::Editables &editables);

  /**
   *  @brief True after a veto on whole objects, which keeps them on the pointer
   */
  bool holding () const { return m_holding; }
  bool preflight (lay::Editables &editables, lay::SelectionPreflight::Action action, const db::DCplxTrans &tr);

private:
  lay::LayoutViewBase *mp_view;
  tl::weak_collection<edt::EditorHooks> m_editor_hooks;
  bool m_holding;

  void move_cancel ();
  void open_editor_hooks ();
  void resume_move ();
  void layer_list_changed (int flags);
  void layer_tab_changed (int);
  void layers_hidden ();
  void issue_edit_events (bool adjust = false);
  bool check_final_move (lay::Editables &editables, lay::SelectionPreflight::Action action, const db::DCplxTrans &tr);
};

}

#endif

