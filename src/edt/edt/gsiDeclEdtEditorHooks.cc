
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


#include <cmath>
#include <memory>
#include "gsiDecl.h"
#include "edtEditorHooks.h"
#include "edtShapeService.h"
#include "edtPathService.h"
#include "edtMainService.h"
#include "edtMoveTrackerService.h"
#include "layObjectInstPath.h"
#include "layLayoutView.h"

namespace gsi
{

struct CancelCommand
{
  explicit CancelCommand (lay::LayoutViewBase *view)
    : source (view), mode (view->mode_name ()) { }

  tl::weak_ptr<lay::LayoutViewBase> source;
  std::string mode;
  bool completed = false;
};

class EditorHooksImpl
  : public edt::EditorHooks
{
public:
  EditorHooksImpl ()
    : edt::EditorHooks ()
  {
    //  .. nothing yet ..
  }

  virtual void begin_create_shapes (lay::CellViewRef &cv, const lay::LayerProperties &layer)
  {
    if (f_begin_create_shapes.can_issue ()) {
      f_begin_create_shapes.issue<edt::EditorHooks, lay::CellViewRef &, const lay::LayerProperties &> (&edt::EditorHooks::begin_create_shapes, cv, layer);
    } else {
      edt::EditorHooks::begin_create_shapes (cv, layer);
    }
  }

  virtual void begin_new_shapes ()
  {
    if (f_begin_new_shapes.can_issue ()) {
      f_begin_new_shapes.issue<edt::EditorHooks> (&edt::EditorHooks::begin_new_shapes);
    } else {
      edt::EditorHooks::begin_new_shapes ();
    }
  }

  virtual void create_shape (const db::Shape &shape, const db::CplxTrans &view_trans)
  {
    if (f_create_shape.can_issue ()) {
      f_create_shape.issue<edt::EditorHooks, const db::Shape &, const db::CplxTrans &> (&edt::EditorHooks::create_shape, shape, view_trans);
    } else {
      edt::EditorHooks::create_shape (shape, view_trans);
    }
  }

  virtual void end_new_shapes ()
  {
    if (f_end_new_shapes.can_issue ()) {
      f_end_new_shapes.issue<edt::EditorHooks> (&edt::EditorHooks::end_new_shapes);
    } else {
      edt::EditorHooks::end_new_shapes ();
    }
  }

  virtual void commit_shapes ()
  {
    if (f_commit_shapes.can_issue ()) {
      f_commit_shapes.issue<edt::EditorHooks> (&edt::EditorHooks::commit_shapes);
    } else {
      edt::EditorHooks::commit_shapes ();
    }
  }

  bool shape_rolled_back () const { return m_shape_rolled_back; }

  void end_with_result (bool rolled_back)
  {
    //  Expose the result only to this hook's matching callback. Restore
    //  the enclosing callback's state even on exceptions or nested edits.
    tl::shared_ptr<EditorHooksImpl> keep_alive (this);
    struct Restore {
      bool &value;
      bool previous;
      ~Restore () { value = previous; }
    } restore { m_shape_rolled_back, m_shape_rolled_back };
    m_shape_rolled_back = rolled_back;
    if (rolled_back) {
      // A reentrant rejection, even at the same location, cannot be
      // dismissed by a Cancel which started before this transaction.
      cancel_command.reset ();
    }
    end_create_shapes ();
  }

  std::weak_ptr<CancelCommand> cancel_command;
  bool notifying_cancel = false;
  bool shape_cancelled (const lay::LayoutViewBase *view, const std::string &mode) const
  {
    auto command = cancel_command.lock ();
    return command && command->completed && view && view == command->source.get () && mode == command->mode;
  }

  void cancelled (const std::string &) { }
  gsi::Callback f_cancelled;

  virtual void end_create_shapes ()
  {
    if (f_end_create_shapes.can_issue ()) {
      f_end_create_shapes.issue<edt::EditorHooks> (&edt::EditorHooks::end_create_shapes);
    } else {
      edt::EditorHooks::end_create_shapes ();
    }
  }

  virtual void begin_create_instances (lay::CellViewRef &cv)
  {
    if (f_begin_create_instances.can_issue ()) {
      f_begin_create_instances.issue<edt::EditorHooks, lay::CellViewRef &> (&edt::EditorHooks::begin_create_instances, cv);
    } else {
      edt::EditorHooks::begin_create_instances (cv);
    }
  }

  virtual void begin_new_instances ()
  {
    if (f_begin_new_instances.can_issue ()) {
      f_begin_new_instances.issue<edt::EditorHooks> (&edt::EditorHooks::begin_new_instances);
    } else {
      edt::EditorHooks::begin_new_instances ();
    }
  }

  virtual void create_instance (const db::Instance &object, const db::CplxTrans &view_trans)
  {
    if (f_create_instance.can_issue ()) {
      f_create_instance.issue<edt::EditorHooks, const db::Instance &, const db::CplxTrans &> (&edt::EditorHooks::create_instance, object, view_trans);
    } else {
      edt::EditorHooks::create_instance (object, view_trans);
    }
  }

  virtual void end_new_instances ()
  {
    if (f_end_new_instances.can_issue ()) {
      f_end_new_instances.issue<edt::EditorHooks> (&edt::EditorHooks::end_new_instances);
    } else {
      edt::EditorHooks::end_new_instances ();
    }
  }

  virtual void commit_instances ()
  {
    if (f_commit_instances.can_issue ()) {
      f_commit_instances.issue<edt::EditorHooks> (&edt::EditorHooks::commit_instances);
    } else {
      edt::EditorHooks::commit_instances ();
    }
  }

  virtual void end_create_instances ()
  {
    if (f_end_create_instances.can_issue ()) {
      f_end_create_instances.issue<edt::EditorHooks> (&edt::EditorHooks::end_create_instances);
    } else {
      edt::EditorHooks::end_create_instances ();
    }
  }

  virtual void begin_edit (lay::CellViewRef &cv_ref)
  {
    if (f_begin_edit.can_issue ()) {
      f_begin_edit.issue<edt::EditorHooks, lay::CellViewRef &> (&edt::EditorHooks::begin_edit, cv_ref);
    } else {
      edt::EditorHooks::begin_edit (cv_ref);
    }
  }

  virtual void begin_edits ()
  {
    if (f_begin_edits.can_issue ()) {
      f_begin_edits.issue<edt::EditorHooks> (&edt::EditorHooks::begin_edits);
    } else {
      edt::EditorHooks::begin_edits ();
    }
  }

  virtual void transformed (const lay::ObjectInstPath &object, const db::ICplxTrans &applied_trans, const db::CplxTrans &view_trans)
  {
    if (f_transformed.can_issue ()) {
      f_transformed.issue<edt::EditorHooks, const lay::ObjectInstPath &, const db::ICplxTrans &, const db::CplxTrans &> (&edt::EditorHooks::transformed, object, applied_trans, view_trans);
    } else {
      edt::EditorHooks::transformed (object, applied_trans, view_trans);
    }
  }

  virtual void modified (const lay::ObjectInstPath &object, const db::Shape &shape, const db::CplxTrans &view_trans)
  {
    if (f_modified.can_issue ()) {
      f_modified.issue<edt::EditorHooks, const lay::ObjectInstPath &, const db::Shape &, const db::CplxTrans &> (&edt::EditorHooks::modified, object, shape, view_trans);
    } else {
      edt::EditorHooks::modified (object, shape, view_trans);
    }
  }

  virtual void end_edits ()
  {
    if (f_end_edits.can_issue ()) {
      f_end_edits.issue<edt::EditorHooks> (&edt::EditorHooks::end_edits);
    } else {
      edt::EditorHooks::end_edits ();
    }
  }

  virtual void commit_edit ()
  {
    if (f_commit_edit.can_issue ()) {
      f_commit_edit.issue<edt::EditorHooks> (&edt::EditorHooks::commit_edit);
    } else {
      edt::EditorHooks::commit_edit ();
    }
  }

  virtual void end_edit ()
  {
    if (f_end_edit.can_issue ()) {
      f_end_edit.issue<edt::EditorHooks> (&edt::EditorHooks::end_edit);
    } else {
      edt::EditorHooks::end_edit ();
    }
  }

  db::DVector unconstrained_instance (const db::Instance &, const db::DPoint &, const db::DVector &, const db::CplxTrans &)
  {
    return db::DVector ();
  }

  db::DVector unconstrained (const std::string &, const db::DPoint &, const db::DVector &, const db::Shape &, const db::CplxTrans &)
  {
    return db::DVector ();
  }

  bool no_veto (const std::string &) { return false; }
  bool allow_point (const std::string &, const db::Shape &, const db::CplxTrans &) { return false; }
  db::Polygon keep_path (const db::Path &, const db::CplxTrans &) { return db::Polygon (); }
  db::Path keep_segment (const db::Path &, const db::CplxTrans &) { return db::Path (); }
  bool allow_delete (const std::vector<lay::ObjectInstPath> &) { return false; }
  bool allow_shapes (lay::CellViewRef &, unsigned int, const std::vector<db::Shape> &, const std::vector<db::Shape> &) { return false; }

  bool allow_bindings (lay::CellViewRef &, const std::vector<int> &, const std::vector<db::properties_id_type> &) { return false; }
  gsi::Callback f_veto_paste_bindings;
  bool defer_paste (lay::CellViewRef &) { return false; }
  bool allow_paste (lay::CellViewRef &, const std::vector<unsigned int> &, const std::vector<db::Shape> &) { return false; }
  void preview_paste (lay::CellViewRef &, const std::vector<unsigned int> &, const std::vector<db::Shape> &) { }
  db::Vector unsnapped_paste (lay::CellViewRef &, const std::vector<unsigned int> &, const std::vector<db::Shape> &) { return db::Vector (); }
  void end_paste_preview (lay::CellViewRef &) { }
  gsi::Callback f_preview_paste;
  gsi::Callback f_snap_paste;
  gsi::Callback f_end_paste_preview;
  gsi::Callback f_can_defer_paste;
  gsi::Callback f_veto_paste;
  gsi::Callback f_veto_selection_boolean;
  gsi::Callback f_veto_shapes;
  gsi::Callback f_veto_point;
  gsi::Callback f_veto_move;
  gsi::Callback f_veto_delete;
  gsi::Callback f_constrain;
  gsi::Callback f_constrain_instance;
  gsi::Callback f_constrain_instance_move;
  gsi::Callback f_path_polygon;
  gsi::Callback f_path_route;
  gsi::Callback f_begin_create_shapes;
  gsi::Callback f_begin_new_shapes;
  gsi::Callback f_create_shape;
  gsi::Callback f_end_new_shapes;
  gsi::Callback f_commit_shapes;
  gsi::Callback f_end_create_shapes;

  gsi::Callback f_begin_create_instances;
  gsi::Callback f_begin_new_instances;
  gsi::Callback f_create_instance;
  gsi::Callback f_end_new_instances;
  gsi::Callback f_commit_instances;
  gsi::Callback f_end_create_instances;

  gsi::Callback f_begin_edit;
  gsi::Callback f_begin_edits;
  gsi::Callback f_transformed;
  gsi::Callback f_modified;
  gsi::Callback f_end_edits;
  gsi::Callback f_commit_edit;
  gsi::Callback f_end_edit;

private:
  bool m_shape_rolled_back = false;
};

static void register_editor_hooks (EditorHooksImpl *hooks, const std::string &name)
{
  edt::EditorHooks::register_editor_hooks (hooks, name);
}

gsi::Class<EditorHooksImpl> decl_EditorHooks ("lay", "EditorHooks",
  gsi::method ("preview_boolean", &edt::preview_boolean, gsi::arg ("background"), gsi::arg ("polygon"),
               gsi::arg ("mode"), gsi::arg ("scratch"),
    "@brief Returns the source handles and writes native Boolean replacements to empty detached Shapes.\n"
    "Consume the handles before changing the background."
  ) +
  gsi::callback ("veto_move", &EditorHooksImpl::no_veto, &EditorHooksImpl::f_veto_move, gsi::arg ("tool"),
    "@brief Optionally reject a guarded move or selection transform before opening its transaction.\n"
    "For supported direct selections, implementing this method requests one final edit batch "
    "before this callback. The tool is 'move' or 'partial'. Return true to refuse with end_edit "
    "and no commit_edit. Whole objects then stay on the pointer and the next motion calls begin_edit again. A standalone transform brackets the batch with begin_edit and end_edit "
    "without commit_edit. False leaves transaction validation in effect. Do not modify the "
    "selection or database, reenter the editor, or retain temporary shape handles."
  ) +
  gsi::callback ("veto_delete", &EditorHooksImpl::allow_delete, &EditorHooksImpl::f_veto_delete, gsi::arg ("objects"),
    "@brief Optionally reject a guarded Delete or Cut before opening its transaction.\n"
    "Called between begin_edit and end_edit with the complete selection from the active cellview. "
    "Paths may include nested or repeated references. Check each path before attributing a removal. "
    "Return true to keep the selection and clipboard unchanged. False leaves transaction validation "
    "in effect. Do not modify the selection or database, reenter the editor, or retain object handles."
  ) +
  gsi::callback ("veto_paste_bindings", &EditorHooksImpl::allow_bindings, &EditorHooksImpl::f_veto_paste_bindings,
                 gsi::arg ("cv"), gsi::arg ("layers"), gsi::arg ("property_ids"),
    "@brief Check for conflicting property bindings before a hierarchy paste.\n"
    "The parallel arrays identify top-level property sets with known destinations. "
    "A layer of -1 indicates an instance. Entries may be omitted or coalesced. "
    "Only reject an unconditional conflict. Do not modify the layout or selection."
  ) +
  gsi::callback ("can_defer_paste", &EditorHooksImpl::defer_paste, &EditorHooksImpl::f_can_defer_paste, gsi::arg ("cv"),
    "@brief Opt in to detached Paste and Duplicate for direct shapes.\n"
    "Return true to defer insertion until the destination is known. This is checked again at placement, "
    "before end_paste_preview, and false then cancels the paste. "
    "Requires veto_paste. Do not modify the database or reenter the editor."
  ) +
  gsi::callback ("preview_paste", &EditorHooksImpl::preview_paste, &EditorHooksImpl::f_preview_paste,
                 gsi::arg ("cv"), gsi::arg ("layer_indices"), gsi::arg ("shapes"),
    "@brief Preview an interactive deferred Paste or Duplicate.\n"
    "After opting in through can_defer_paste, receive the initial placement and snapped updates. "
    "Parallel arrays give destination layout layer indices and temporary shapes in local database units. "
    "Do not retain handles, modify the database or reenter the editor. A preview does not decide placement."
  ) +
  gsi::callback ("snap_paste", &EditorHooksImpl::unsnapped_paste, &EditorHooksImpl::f_snap_paste,
                 gsi::arg ("cv"), gsi::arg ("layer_indices"), gsi::arg ("shapes"),
    "@brief Suggest a shift for an interactive deferred Paste or Duplicate that follows the pointer.\n"
    "Called with each motion before preview_paste. The arguments are the same. Return the shift for the "
    "complete paste in local database units, or zero to keep it. A distance that is entered as a number is not "
    "asked about. Do not retain handles, modify the database or reenter the editor."
  ) +
  gsi::callback ("end_paste_preview", &EditorHooksImpl::end_paste_preview, &EditorHooksImpl::f_end_paste_preview,
                 gsi::arg ("cv"),
    "@brief Clear a paste preview on cancellation, or at placement after the final can_defer_paste check and before veto_paste.\n"
    "A numeric placement may differ from the last preview. Do not modify the database or reenter the editor."
  ) +
  gsi::callback ("veto_paste", &EditorHooksImpl::allow_paste, &EditorHooksImpl::f_veto_paste,
                 gsi::arg ("cv"), gsi::arg ("layer_indices"), gsi::arg ("shapes"),
    "@brief Return true to reject the complete paste before opening a transaction.\n"
    "Parallel arrays give destination layout layer indices and final shapes in local database units. "
    "There is no edit session. Do not retain handles, modify the database or reenter the editor. "
    "False leaves transaction validation in effect."
  ) +
  gsi::callback ("veto_selection_boolean", &EditorHooksImpl::allow_shapes, &EditorHooksImpl::f_veto_selection_boolean,
                 gsi::arg ("cv"), gsi::arg ("layer_index"), gsi::arg ("removed"), gsi::arg ("added"),
    "@brief Return true to reject a guarded selection Boolean before opening its transaction.\n"
    "The original shapes to remove and final polygons to insert are on the target cellview's layout layer, "
    "in local database units. Stencils outside the target are excluded. There is no shape creation session. "
    "Do not retain handles, modify the selection or database, or reenter the editor."
  ) +
  gsi::callback ("veto_shapes", &EditorHooksImpl::allow_shapes, &EditorHooksImpl::f_veto_shapes,
                 gsi::arg ("cv"), gsi::arg ("layer_index"), gsi::arg ("removed"), gsi::arg ("added"),
    "@brief Optionally reject a guarded box, path or polygon before opening its transaction.\n"
    "During a shape creation session, this callback receives the target cellview and layout layer index, "
    "the original shapes to remove and the final shapes to insert in local database units, including "
    "combine-mode results. Return true to reject the shape with end_create_shapes and no commit_shapes. "
    "The drawing stays open and the next input starts a new session with begin_create_shapes. "
    "False leaves transaction validation in effect. A rejection there has the same result. Do not modify the database, reenter the editor "
    "or retain shape handles beyond this call."
  ) +
  gsi::callback ("veto_point", &EditorHooksImpl::allow_point, &EditorHooksImpl::f_veto_point,
                 gsi::arg ("tool"), gsi::arg ("shape"), gsi::arg ("view_trans"),
    "@brief Optionally reject a click before it fixes a point of a guarded shape in Add mode.\n"
    "The tool is 'path-start' for the first point of a path and 'path' for the following ones. "
    "'box-start' and 'polygon-start' come with an empty box at the first point. 'polygon' comes with a path "
    "of zero width along the edges fixed so far. The side of the interior is not known yet. "
    "'path-via:' followed by the name of a via type asks for the path and the via at its last point. "
    "Without a segment, all points of that path are the same. "
    "The temporary shape is in local database units and already contains the new point, after any "
    "correction by constrain. view_trans maps it to view micrometers. Return true to ignore the click. "
    "A rejected first point ends the session with end_create_shapes. Later, the points already fixed stay "
    "and the drawing continues. Only reject what no further point can repair, because the finished "
    "shape is still checked by veto_shapes. Do not modify the database, reenter the editor or "
    "retain the shape handle beyond this call."
  ) +
  gsi::callback ("path_polygon", &EditorHooksImpl::keep_path, &EditorHooksImpl::f_path_polygon,
                 gsi::arg ("path"), gsi::arg ("view_trans"),
    "@brief Optionally replace a guarded path with a polygon in Add mode.\n"
    "The path includes the current width and end extensions. Input and output are local database units. "
    "view_trans maps them to view micrometers. Return an empty polygon to keep the native path. "
    "The first nonempty outline is used for the marker and shape preview. It is requested again "
    "before insertion, including a segment ending at a via. Do not modify the layout or reenter the editor."
  ) +
  gsi::callback ("constrain_instance", &EditorHooksImpl::unconstrained_instance, &EditorHooksImpl::f_constrain_instance,
                 gsi::arg ("instance"), gsi::arg ("target"), gsi::arg ("grid"), gsi::arg ("view_trans"),
    "@brief Optionally adjusts the position of a new, guarded instance before create_instance.\n"
    "The temporary instance (possibly an array) is in local database units, at the position of the "
    "pointer. target is that displacement and grid the edit grid, both in micrometers. "
    "Return a displacement in micrometers. It is ignored unless the result stays on the grid. "
    "The same correction is requested again for the final click. Do not modify the database, reenter "
    "the editor or retain the instance handle beyond this call."
  ) +
  gsi::callback ("constrain_instance_move", &EditorHooksImpl::unconstrained_instance, &EditorHooksImpl::f_constrain_instance_move,
                 gsi::arg ("instance"), gsi::arg ("target"), gsi::arg ("grid"), gsi::arg ("view_trans"),
    "@brief Optionally snap one direct instance before reporting its translation.\n"
    "A sole hook may correct the proposed displacement in micrometers before transformed. "
    "An empty correction leaves the usual callbacks in place. The instance is at its original "
    "position. Do not modify the layout, retain the instance or reenter the editor."
  ) +
  gsi::callback ("path_route", &EditorHooksImpl::keep_segment, &EditorHooksImpl::f_path_route,
                 gsi::arg ("path"), gsi::arg ("view_trans"),
    "@brief Optionally supply all points of a guarded path in Add mode, with new bends before the pointer.\n"
    "The last point of the path is the pointer after the grid, but before angle constraints. The others "
    "are fixed by clicks. Return a path to replace all points, or an empty path to continue with constrain. "
    "Only the points of the result are used. One click, Enter or via takes them, and one Backspace "
    "removes them again. Input and output are local database units. view_trans maps them to view micrometers. "
    "Do not modify the layout or reenter the editor."
  ) +
  gsi::callback ("constrain", &EditorHooksImpl::unconstrained, &EditorHooksImpl::f_constrain,
                 gsi::arg ("tool"), gsi::arg ("target"), gsi::arg ("grid"), gsi::arg ("shape"), gsi::arg ("view_trans"),
    "@brief Suggest a correction to the snapped input. Zero preserves the native proposal.\n"
    "Target, grid and return vector are in view micrometers. Shape is a temporary DBU-space "
    "candidate. For a move, target represents translation and candidates come from the edit batch. "
    "This callback must not modify the database or open transactions."
  ) +
  gsi::callback ("begin_create_shapes", &EditorHooksImpl::begin_create_shapes, &EditorHooksImpl::f_begin_create_shapes, gsi::arg ("cellview"), gsi::arg ("layer"),
    "@brief Shape creation protocol - begin session\n"
    "This method is called to initiate a shape creation session. The session is ended with "
    "\\end_create_shapes. Between these calls, new objects are announced with \\begin_new_shapes, "
    "\\create_shape and \\end_new_shapes calls. These calls are repeated to indicate changes in the objects "
    "created.\n"
    "\n"
    "\\commit_shapes is called once before \\end_create_shapes to indicate that the last set of "
    "objects is committed to the database."
  ) +
  gsi::callback ("begin_new_shapes", &EditorHooksImpl::begin_new_shapes, &EditorHooksImpl::f_begin_new_shapes,
    "@brief Shape creation protocol - begin new shapes\n"
    "See \\begin_create_shapes for a description of the protocol."
  ) +
  gsi::callback ("create_shape", &EditorHooksImpl::create_shape, &EditorHooksImpl::f_create_shape, gsi::arg ("shape"), gsi::arg ("view_trans"),
    "@brief Shape creation protocol - indicate a new object\n"
    "See \\begin_create_shapes for a description of the protocol."
  ) +
  gsi::callback ("end_new_shapes", &EditorHooksImpl::end_new_shapes, &EditorHooksImpl::f_end_new_shapes,
    "@brief Shape creation protocol - finish list of new shapes\n"
    "See \\begin_create_shapes for a description of the protocol."
  ) +
  gsi::callback ("commit_shapes", &EditorHooksImpl::commit_shapes, &EditorHooksImpl::f_commit_shapes,
    "@brief Shape creation protocol - commit new objects\n"
    "See \\begin_create_shapes for a description of the protocol."
  ) +
  gsi::method ("shape_rolled_back", &EditorHooksImpl::shape_rolled_back,
    "@brief True during \\end_create_shapes if the editor's nonempty drawing transaction was rolled back.\n"
    "A cancellation or a veto before the transaction starts does not count."
  ) +
  gsi::callback ("cancelled", &EditorHooksImpl::cancelled, &EditorHooksImpl::f_cancelled, gsi::arg ("mode"),
    "@brief An explicit Cancel command has completed in the current view.\n"
    "@param mode The tool active when the command started.\n"
    "Switching tools and other implicit cancellations do not invoke this callback."
  ) +
  gsi::method ("shape_cancelled", &EditorHooksImpl::shape_cancelled, gsi::arg ("view"), gsi::arg ("mode"),
    "@brief True during Cancel notification for the original view and tool, unless a new shape rolled back.\n"
    "Available to participating hooks from the first \\cancelled callback to the last."
  ) +
  gsi::callback ("end_create_shapes", &EditorHooksImpl::end_create_shapes, &EditorHooksImpl::f_end_create_shapes,
    "@brief Shape creation protocol - finish session\n"
    "See \\begin_create for a description of the protocol."
  ) +
  gsi::callback ("begin_create_instances", &EditorHooksImpl::begin_create_instances, &EditorHooksImpl::f_begin_create_instances, gsi::arg ("cellview"),
    "@brief Instance creation protocol - begin session\n"
    "This method is called to initiate an instance creation session. The session is ended with "
    "\\end_create_instances. Between these calls, new objects are announced with \\begin_new_instances, "
    "\\create_instance and \\end_new_instances calls. These calls are repeated to indicate changes in the objects "
    "created.\n"
    "\n"
    "\\commit_instances is called once before \\end_create_instances to indicate that the last set of "
    "objects is committed to the database."
  ) +
  gsi::callback ("begin_new_instances", &EditorHooksImpl::begin_new_instances, &EditorHooksImpl::f_begin_new_instances,
    "@brief Instance creation protocol - begin new instances\n"
    "See \\begin_create_instances for a description of the protocol."
  ) +
  gsi::callback ("create_instance", &EditorHooksImpl::create_instance, &EditorHooksImpl::f_create_instance, gsi::arg ("instance"), gsi::arg ("view_trans"),
    "@brief Instance creation protocol - indicate a new object\n"
    "See \\begin_create_instances for a description of the protocol."
  ) +
  gsi::callback ("end_new_instances", &EditorHooksImpl::end_new_instances, &EditorHooksImpl::f_end_new_instances,
    "@brief Instance creation protocol - finish list of new instances\n"
    "See \\begin_create_instances for a description of the protocol."
  ) +
  gsi::callback ("commit_instances", &EditorHooksImpl::commit_instances, &EditorHooksImpl::f_commit_instances,
    "@brief Instance creation protocol - commit new objects\n"
    "See \\begin_create_instances for a description of the protocol."
  ) +
  gsi::callback ("end_create_instances", &EditorHooksImpl::end_create_instances, &EditorHooksImpl::f_end_create_instances,
    "@brief Instance creation protocol - finish session\n"
    "See \\begin_create for a description of the protocol."
  ) +
  gsi::callback ("begin_edit", &EditorHooksImpl::begin_edit, &EditorHooksImpl::f_begin_edit, gsi::arg ("cellview"),
    "@brief Editing protocol - begin session\n"
    "This method is called to initiate an object editing session. The session is ended with "
    "\\end_edit. Between these calls, edits are announced with \\begin_edits, "
    "\\transformed or \\modified and \\end_edits calls. These calls are repeated to indicate changes in the objects "
    "modified while moving the mouse for example.\n"
    "\n"
    "\\commit_edit is called once before \\end_edit to indicate that the last set of "
    "objects are committed to the database."
  ) +
  gsi::callback ("begin_edits", &EditorHooksImpl::begin_edits, &EditorHooksImpl::f_begin_edits,
    "@brief Editing protocol - begin edits\n"
    "See \\begin_edit for a description of the protocol."
  ) +
  gsi::callback ("transformed", &EditorHooksImpl::transformed, &EditorHooksImpl::f_transformed, gsi::arg ("object"), gsi::arg ("applied_trans"), gsi::arg ("view_trans"),
    "@brief Editing protocol - indicate an object transformation\n"
    "See \\begin_edit for a description of the protocol.\n"
    "\n"
    "@param object A path to the modified object\n"
    "@param applied_trans The DBU-space of the transformation applied to the object\n"
    "@param view_trans The combined transformation of DBU space to view space\n"
    "\n"
    "Note that 'object' is the original, unmodified objects to which 'applied_trans' will be applied upon commit."
  ) +
  gsi::callback ("modified", &EditorHooksImpl::modified, &EditorHooksImpl::f_modified, gsi::arg ("object"), gsi::arg ("shape"), gsi::arg ("view_trans"),
    "@brief Modification protocol - indicate a modified object\n"
    "See \\begin_edit for a description of the protocol."
    "\n"
    "@param object A path to the modified object\n"
    "@param shape The new, modified shape\n"
    "@param view_trans The combined transformation of DBU space to view space\n"
    "\n"
    "Note that 'object' is the original, unmodified objects while 'shape' is the modified shape. This shape object is a synthetic reference "
    "and does not exist in the database yet.\n"
  ) +
  gsi::callback ("end_edits", &EditorHooksImpl::end_edits, &EditorHooksImpl::f_end_edits,
    "@brief Editing protocol - finish list of edits\n"
    "See \\begin_edit for a description of the protocol."
  ) +
  gsi::callback ("commit_edit", &EditorHooksImpl::commit_edit, &EditorHooksImpl::f_commit_edit,
    "@brief Editing protocol - commit new objects\n"
    "See \\begin_edit for a description of the protocol."
  ) +
  gsi::callback ("end_edit", &EditorHooksImpl::end_edit, &EditorHooksImpl::f_end_edit,
    "@brief Editing protocol - finish session\n"
    "See \\begin_edit for a description of the protocol."
  ) +
  gsi::method ("technology=", &EditorHooksImpl::set_technology, gsi::arg ("technology"),
    "@brief sets the name of the technology the hooks are associated with\n"
    "This will clear all technology associations and associate the hooks with that technology only.\n"
  ) +
  gsi::method ("clear_technologies", &EditorHooksImpl::clear_technologies,
    "@brief Clears the list of technologies the hooks are associated with.\n"
    "See also \\add_technology.\n"
  ) +
  gsi::method ("add_technology", &EditorHooksImpl::add_technology, gsi::arg ("tech"),
    "@brief Additionally associates the hooks with the given technology.\n"
    "See also \\clear_technologies.\n"
  ) +
  gsi::method ("is_for_technology", &EditorHooksImpl::is_for_technology, gsi::arg ("tech"),
    "@brief Returns a value indicating whether the hooks are associated with the given technology.\n"
    "The method is equivalent to checking whether the \\technologies list is empty.\n"
  ) +
  gsi::method ("for_technologies", &EditorHooksImpl::for_technologies,
    "@brief Returns a value indicating whether the hooks are associated with any technology.\n"
  ) +
  gsi::method ("technologies", &EditorHooksImpl::get_technologies,
    "@brief Gets the list of technologies these hooks are associated with.\n"
  ) +
  gsi::method ("name", &EditorHooksImpl::name,
    "@brief Gets the name of the hooks object.\n"
    "This is the name, the object was registered under in the system."
  ) +
  gsi::method_ext ("register", &register_editor_hooks, gsi::arg ("name"),
    "@brief Registers the hooks in the system.\n"
    "The hooks will not be active before they are registered in the system. Registration will "
    "also transfer object ownership to the system.\n"
    "\n"
    "The name is arbitary, but should be unique. Upon registration, this hooks object will "
    "replace others with the same name already registered in the system. This will simplify "
    "debugging as you can re-run the same code, without accumulating hooks.\n"
  ),
  "@brief An implementation base class for editor hooks\n"
  "\n"
  "Editor hooks allow implementing technology-specific callbacks into the editor "
  "for example to implement visual feedback about DRC rules.\n"
  "\n"
  "This class provides the basic interface. To implement callbacks, use the \\EditorHooks class. "
  "You should not need to instantiate this class.\n"
  "\n"
  "The following is an excample for editor hooks that add DRC space indicators for polygon-alike shapes,\n"
  "It implements the shape creation protocol to capture new shapes and the modification protocol to "
  "capture shape manipulations. It displays a halo following hard-coded DRC rules to indicate the "
  "forbidden zones around the shapes:\n"
  "\n"
  "@code\n"
  "class MyEditorHooks < RBA::EditorHooks\n"
  "\n"
  "  def initialize()\n"
  "  \n"
  "    register(\"editor_hooks_demo\")\n"
  "\n"
  "    cleanup    \n"
  "\n"
  "    # some demo values    \n"
  "    @spaces = {\n"
  "      RBA::LayerInfo::new(1, 0) => [ 0.2, RBA::Region::Euclidian ],\n"
  "      RBA::LayerInfo::new(2, 0) => [ 0.5, RBA::Region::Projection ]\n"
  "    }\n"
  "    \n"
  "  end\n"
  "\n"
  "  # Utilities\n"
  "  \n"
  "  # pick the space value from layer or set to nil\n"
  "  def set_space_from_layer(layer_index)\n"
  "    lp = @layout.get_info(layer_index)\n"
  "    if @spaces[lp]\n"
  "      (s, m) = @spaces[lp]\n"
  "      @space = s / @layout.dbu\n"
  "      @metrics = m\n"
  "    else\n"
  "      @space = nil\n"
  "    end\n"
  "  end\n"
  "      \n"
  "  def add_marker_from_shape(shape, trans)\n"
  "  \n"
  "    if !@space\n"
  "      return   # no space value set\n"
  "    end\n"
  "    \n"
  "    p = shape.polygon\n"
  "    if !p\n"
  "      return   # not a polygon-like object\n"
  "    end\n"
  "    \n"
  "    r = RBA::Region::new\n"
  "    # maintain 2-point polygons for the first edge drawn\n"
  "    r.merged_semantics = (p.num_points != 2)\n"
  "    r.insert(p)\n"
  "    \n"
  "    # compute DRC hull and prepare markers\n"
  "    r.drc_hull(@metrics, @space).each do |pp|\n"
  "      m = RBA::Marker::new(@view)\n"
  "      m.line_style = 2\n"
  "      m.vertex_size = 0\n"
  "      m.set_polygon(trans * pp)\n"
  "      @markers.append(m)\n"
  "    end\n"
  "    \n"
  "  end\n"
  "  \n"
  "  # setup session\n"
  "  def start(cv)\n"
  "    cleanup\n"
  "    @view = cv.view\n"
  "    @layout = cv.layout\n"
  "  end\n"
  "  \n"
  "  # end session\n"
  "  def cleanup\n"
  "    @space = nil\n"
  "    @view = nil\n"
  "    @layout = nil\n"
  "    clear_markers\n"
  "  end\n"
  "  \n"
  "  def clear_markers\n"
  "    @markers && @markers.each do |m|\n"
  "      # this is how a marker gets removed in Ruby:\n"
  "      m._destroy\n"
  "    end\n"
  "    @markers = []\n"
  "  end\n"
  "        \n"
  "  # Shape creation protocol\n"
  "  \n"
  "  def begin_create_shapes(cv, layer)\n"
  "    start(cv)\n"
  "    set_space_from_layer(layer.layer_index)\n"
  "  end\n"
  "\n"
  "  def begin_new_shapes\n"
  "    clear_markers\n"
  "  end\n"
  "\n"
  "  def create_shape(shape, trans)\n"
  "    add_marker_from_shape(shape, trans)\n"
  "  end\n"
  "      \n"
  "  def end_create_shapes\n"
  "    cleanup\n"
  "  end\n"
  "    \n"
  "  # Modification protocol\n"
  "  \n"
  "  def begin_edit(cv)\n"
  "    start(cv)\n"
  "  end\n"
  "\n"
  "  def begin_edits\n"
  "    # create new markers\n"
  "    clear_markers\n"
  "  end\n"
  "\n"
  "  # transformation of a shape or instance\n"
  "  def transformed(path, applied, trans)\n"
  "    if path.shape\n"
  "      set_space_from_layer(path.layer)\n"
  "      add_marker_from_shape(path.shape, trans * applied)\n"
  "    end\n"
  "  end\n"
  "\n"
  "  # modification of a shape\n"
  "  def modified(path, shape, trans)\n"
  "    set_space_from_layer(path.layer)\n"
  "    add_marker_from_shape(shape, trans)\n"
  "  end\n"
  "\n"
  "  def end_edit\n"
  "    cleanup\n"
  "  end\n"
  "  \n"
  "end\n"
  "\n"
  "# instantiation of the hooks object\n"
  "MyEditorHooks::new\n"
  "@/code\n"
  "\n"
  "The EditorHooks class has been introduced in version 0.29.1."
);

}

namespace edt
{

bool
request_binding_veto (EditorHooks *hook, lay::CellViewRef &cv, const std::vector<int> &layers, const std::vector<db::properties_id_type> &ids)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_paste_bindings.can_issue () &&
         impl->f_veto_paste_bindings.issue<gsi::EditorHooksImpl, bool, lay::CellViewRef &, const std::vector<int> &, const std::vector<db::properties_id_type> &> (
             &gsi::EditorHooksImpl::allow_bindings, cv, layers, ids);
}

bool
can_defer_paste (EditorHooks *hook, lay::CellViewRef &cv)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_paste.can_issue () && impl->f_can_defer_paste.can_issue () &&
         impl->f_can_defer_paste.issue<gsi::EditorHooksImpl, bool, lay::CellViewRef &> (&gsi::EditorHooksImpl::defer_paste, cv);
}

bool
wants_paste_preview (EditorHooks *hook)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_preview_paste.can_issue ();
}

void
preview_paste (EditorHooks *hook, lay::CellViewRef &cv, const std::vector<unsigned int> &layers, const std::vector<db::Shape> &shapes)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  if (impl && impl->f_preview_paste.can_issue ()) {
    impl->f_preview_paste.issue<gsi::EditorHooksImpl, lay::CellViewRef &, const std::vector<unsigned int> &, const std::vector<db::Shape> &> (
        &gsi::EditorHooksImpl::preview_paste, cv, layers, shapes);
  }
}

db::Vector
snap_paste (EditorHooks *hook, lay::CellViewRef &cv, const std::vector<unsigned int> &layers, const std::vector<db::Shape> &shapes)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  if (impl && impl->f_snap_paste.can_issue ()) {
    return impl->f_snap_paste.issue<gsi::EditorHooksImpl, db::Vector, lay::CellViewRef &, const std::vector<unsigned int> &, const std::vector<db::Shape> &> (
        &gsi::EditorHooksImpl::unsnapped_paste, cv, layers, shapes);
  }
  return db::Vector ();
}

void
end_paste_preview (EditorHooks *hook, lay::CellViewRef &cv)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  if (impl && impl->f_end_paste_preview.can_issue ()) {
    impl->f_end_paste_preview.issue<gsi::EditorHooksImpl, lay::CellViewRef &> (&gsi::EditorHooksImpl::end_paste_preview, cv);
  }
}

bool
veto_paste (EditorHooks *hook, lay::CellViewRef &cv, const std::vector<unsigned int> &layers, const std::vector<db::Shape> &shapes)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_paste.can_issue () &&
         impl->f_veto_paste.issue<gsi::EditorHooksImpl, bool, lay::CellViewRef &, const std::vector<unsigned int> &, const std::vector<db::Shape> &> (
             &gsi::EditorHooksImpl::allow_paste, cv, layers, shapes);
}

bool
wants_selection_boolean_veto (EditorHooks *hook)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_selection_boolean.can_issue ();
}

bool
veto_selection_boolean (EditorHooks *hook, lay::CellViewRef &cv, unsigned int layer,
                         const std::vector<db::Shape> &removed, const std::vector<db::Shape> &added)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_selection_boolean.can_issue () &&
         impl->f_veto_selection_boolean.issue<gsi::EditorHooksImpl, bool, lay::CellViewRef &, unsigned int,
                                   const std::vector<db::Shape> &, const std::vector<db::Shape> &> (
             &gsi::EditorHooksImpl::allow_shapes, cv, layer, removed, added);
}

bool
wants_shape_veto (EditorHooks *hook)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_shapes.can_issue ();
}

void
EditorHooks::finish_create_shapes (bool rolled_back)
{
  if (auto impl = dynamic_cast<gsi::EditorHooksImpl *> (this)) {
    impl->end_with_result (rolled_back);
  } else {
    end_create_shapes ();
  }
}

std::function<void ()>
EditorHooks::prepare_cancel (lay::LayoutViewBase *view)
{
  if (! view || ! view->active_cellview ().is_valid ()) {
    return {};
  }

  // The drawing may already have closed its hooks after a failed commit,
  // without receiving another mouse move before Cancel.
  auto tech = view->active_cellview ()->layout ().technology ();
  auto hooks = get_editor_hooks (tech ? tech->name () : std::string ());
  auto command = std::make_shared<gsi::CancelCommand> (view);
  std::vector<tl::weak_ptr<gsi::EditorHooksImpl>> pending;
  for (auto h = hooks.begin (); h != hooks.end (); ++h) {
    auto impl = dynamic_cast<gsi::EditorHooksImpl *> (h.operator-> ());
    // A nested Cancel must not replace a notification still due for the
    // original tool. A later shape rollback releases that association.
    if (impl && ! impl->notifying_cancel && impl->cancel_command.expired () && impl->f_cancelled.can_issue ()) {
      impl->cancel_command = command;
      pending.emplace_back (impl);
    }
  }
  if (pending.empty ()) {
    return {};
  }

  return [command, pending = std::move (pending)] () mutable {
    // Publish the outcome before an observer can process events, switch
    // tabs, or start another edit which would display the old rejection.
    command->completed = true;
    for (auto &target : pending) {
      if (! command->source || command->source.get () != lay::LayoutView::current ()) {
        return;
      }
      tl::shared_ptr<gsi::EditorHooksImpl> hook (target.get ());
      if (! hook || hook->cancel_command.lock () != command || ! hook->f_cancelled.can_issue ()) {
        continue;
      }
      // A listener can explicitly cancel its own new drawing. Deliver that
      // result to the other hooks without calling this listener recursively.
      hook->notifying_cancel = true;
      try {
        hook->f_cancelled.issue<gsi::EditorHooksImpl, const std::string &> (&gsi::EditorHooksImpl::cancelled, command->mode);
      } catch (tl::CancelException &) {
        // The command is already complete. Keep notifying other hooks.
      } catch (tl::Exception &ex) {
        tl::warn << ex.msg ();
      } catch (...) {
        tl::warn << "Failed to notify a Cancel observer";
      }
      if (hook) {
        hook->notifying_cancel = false;
      }
    }
  };
}

bool
request_shape_veto (EditorHooks *hook, lay::CellViewRef &cv, unsigned int layer,
                    const std::vector<db::Shape> &removed, const std::vector<db::Shape> &added)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_shapes.can_issue () &&
         impl->f_veto_shapes.issue<gsi::EditorHooksImpl, bool, lay::CellViewRef &, unsigned int,
                                   const std::vector<db::Shape> &, const std::vector<db::Shape> &> (
             &gsi::EditorHooksImpl::allow_shapes, cv, layer, removed, added);
}

bool
wants_delete_veto (EditorHooks *hook)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_delete.can_issue ();
}

bool
request_delete_veto (EditorHooks *hook, const std::vector<lay::ObjectInstPath> &objects)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_delete.can_issue () &&
         impl->f_veto_delete.issue<gsi::EditorHooksImpl, bool, const std::vector<lay::ObjectInstPath> &> (&gsi::EditorHooksImpl::allow_delete, objects);
}

bool
wants_move_veto (EditorHooks *hook)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_move.can_issue ();
}

bool
request_move_veto (EditorHooks *hook, const std::string &tool)
{
  auto impl = dynamic_cast<gsi::EditorHooksImpl *> (hook);
  return impl && impl->f_veto_move.can_issue () &&
         impl->f_veto_move.issue<gsi::EditorHooksImpl, bool, const std::string &> (&gsi::EditorHooksImpl::no_veto, tool);
}

db::Polygon
request_path_polygon (const tl::weak_collection<EditorHooks> &hooks,
                      const db::Path &path, const db::CplxTrans &view_trans)
{
  for (auto h = hooks.begin (); h != hooks.end (); ++h) {
    auto hook = dynamic_cast<const gsi::EditorHooksImpl *> (h.operator-> ());
    if (hook && hook->f_path_polygon.can_issue ()) {
      try {
        db::Polygon poly = hook->f_path_polygon.issue<gsi::EditorHooksImpl, db::Polygon, const db::Path &, const db::CplxTrans &> (
            &gsi::EditorHooksImpl::keep_path, path, view_trans);
        if (poly.vertices () >= 3) {
          return poly;
        }
      } catch (tl::CancelException &) {
        break;
      } catch (tl::Exception &ex) {
        tl::error << ex.msg ();
      } catch (std::exception &ex) {
        tl::error << ex.what ();
      }
    }
  }
  return db::Polygon ();
}

db::Path
request_path_route (const tl::weak_collection<EditorHooks> &hooks,
                    const db::Path &path, const db::CplxTrans &view_trans)
{
  for (auto h = hooks.begin (); h != hooks.end (); ++h) {
    auto hook = dynamic_cast<const gsi::EditorHooksImpl *> (h.operator-> ());
    if (hook && hook->f_path_route.can_issue ()) {
      try {
        db::Path routed = hook->f_path_route.issue<gsi::EditorHooksImpl, db::Path, const db::Path &, const db::CplxTrans &> (
            &gsi::EditorHooksImpl::keep_segment, path, view_trans);
        if (routed.points () >= 2) {
          return routed;
        }
      } catch (tl::CancelException &) {
        break;
      } catch (tl::Exception &ex) {
        tl::error << ex.msg ();
      } catch (std::exception &ex) {
        tl::error << ex.what ();
      }
    }
  }
  return db::Path ();
}

bool
request_point_veto (const tl::weak_collection<EditorHooks> &hooks, const std::string &tool,
                    const db::Shape &shape, const db::CplxTrans &view_trans)
{
  for (auto h = hooks.begin (); h != hooks.end (); ++h) {
    auto hook = dynamic_cast<const gsi::EditorHooksImpl *> (h.operator-> ());
    if (hook && hook->f_veto_point.can_issue ()) {
      try {
        if (hook->f_veto_point.issue<gsi::EditorHooksImpl, bool, const std::string &, const db::Shape &, const db::CplxTrans &> (
              &gsi::EditorHooksImpl::allow_point, tool, shape, view_trans)) {
          return true;
        }
      } catch (tl::CancelException &) {
        break;
      } catch (tl::Exception &ex) {
        tl::error << ex.msg ();
      } catch (std::exception &ex) {
        tl::error << ex.what ();
      }
    }
  }
  return false;
}

db::DVector
constrain_instance (const tl::weak_collection<EditorHooks> &hooks, const db::Instance &instance,
                    const db::DPoint &target, const db::DVector &grid, const db::CplxTrans &view_trans, bool moving)
{
  for (auto h = hooks.begin (); h != hooks.end (); ++h) {
    auto hook = dynamic_cast<const gsi::EditorHooksImpl *> (h.operator-> ());
    if (! hook) {
      continue;
    }
    const auto &callback = moving ? hook->f_constrain_instance_move : hook->f_constrain_instance;
    if (callback.can_issue ()) {
      try {
        db::DVector d = callback.issue<gsi::EditorHooksImpl, db::DVector, const db::Instance &, const db::DPoint &,
                                       const db::DVector &, const db::CplxTrans &> (
          &gsi::EditorHooksImpl::unconstrained_instance, instance, target, grid, view_trans);
        if (d != db::DVector () && std::isfinite (d.x ()) && std::isfinite (d.y ())) {
          return d;
        }
      } catch (tl::CancelException &) {
        break;
      } catch (tl::Exception &ex) {
        tl::error << ex.msg ();
      } catch (std::exception &ex) {
        tl::error << ex.what ();
      }
    }
  }
  return db::DVector ();
}

db::DVector
constrain (const tl::weak_collection<EditorHooks> &hooks, const std::string &tool,
           const db::DPoint &target, const db::DVector &grid,
           const db::Shape &shape, const db::CplxTrans &view_trans)
{
  for (auto h = hooks.begin (); h != hooks.end (); ++h) {
    auto hook = dynamic_cast<const gsi::EditorHooksImpl *> (h.operator-> ());
    if (hook && hook->f_constrain.can_issue ()) {
      try {
        db::DVector d = hook->f_constrain.issue<gsi::EditorHooksImpl, db::DVector, const std::string &, const db::DPoint &,
                                               const db::DVector &, const db::Shape &, const db::CplxTrans &> (
            &gsi::EditorHooksImpl::unconstrained, tool, target, grid, shape, view_trans);
        if (d != db::DVector () && std::isfinite (d.x ()) && std::isfinite (d.y ())) {
          return d;
        }
      } catch (tl::CancelException &) {
        break;
      } catch (tl::Exception &ex) {
        tl::error << ex.msg ();
      } catch (std::exception &ex) {
        tl::error << ex.what ();
      }
    }
  }
  return db::DVector ();
}

} // namespace edt
