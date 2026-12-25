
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

#ifndef HDR_layMove
#define HDR_layMove

#include "laybasicCommon.h"
#include "layEditorServiceBase.h"
#include "dbManager.h"

#include <memory>

namespace lay {

LAYBASIC_PUBLIC extern std::string move_editor_options_name;
LAYBASIC_PUBLIC extern std::string move_function_name;
LAYBASIC_PUBLIC extern std::string move_distance_setter_name;

class LayoutViewBase;

// Optional capability of a move observer. Keep the Editable ABI unchanged.
class LAYBASIC_PUBLIC MovePreflight
{
public:
  virtual ~MovePreflight () { }
  virtual bool veto_move (lay::Editables &editables) = 0;
  // After a veto: the selection stays on the pointer instead of returning.
  virtual bool holds_move () const { return false; }
};

// Commands on a selection have no live move session. Keep this optional
// interface separate from the existing Editable and MovePreflight vtables.
class LAYBASIC_PUBLIC SelectionPreflight
{
public:
  enum Action { Transform, Remove, MoveBy, PointMove, Paste };
  virtual ~SelectionPreflight () { }
  virtual bool veto_selection (Editables &editables, Action action, const db::DCplxTrans &tr) = 0;
  static bool veto (Editables &editables, Action action, const db::DCplxTrans &tr = db::DCplxTrans ());
};

// An opt-in clipboard receiver can prepare a complete placement off-layout.
// Only the private plugin implementations own state, preserving the ABI of
// the installed MoveService and Editable classes.
class LAYBASIC_PUBLIC DeferredPaste
{
public:
  virtual ~DeferredPaste () { }
  virtual db::DBox bbox () const = 0;
  virtual db::DTrans move (const db::DPoint &start, const db::DPoint &p, lay::angle_constraint_type ac, db::DFTrans rotate) = 0;
  virtual bool commit (const db::DVector *distance, const db::DCplxTrans *transform) = 0;
};

// Tells whether a point is on a selected object itself, not just inside the
// bounding box of the selection. Returns false for a foreign editable.
class LAYBASIC_PUBLIC SelectionProbe
{
public:
  virtual ~SelectionProbe () { }
  virtual bool probe_selection (Editable &editable, const db::DPoint &p, bool &hit) = 0;
};

class LAYBASIC_PUBLIC PasteProvider
{
public:
  virtual ~PasteProvider () { }
  virtual std::unique_ptr<DeferredPaste> prepare_paste (bool interactive) = 0;
};

class LAYBASIC_PUBLIC MoveService :
    public lay::EditorServiceBase
{
public: 
  MoveService (lay::LayoutViewBase *view);
  ~MoveService ();

  bool start_move (db::Transaction *transaction = 0, bool transient_selection = false);
  void finish_move ();
  //  Moves the selection while the button is held, without leaving the Select mode
  bool start_drag (const db::DPoint &p, unsigned int buttons);
  bool dragging () const { return m_dragging; }

  bool configure (const std::string &name, const std::string &value);
  void function (const std::string &name, const std::string &value);
  void finish_transaction ();
  void cancel_transaction ();
  bool pending_paste () const { return m_dragging && (mp_transaction.get () || deferred_paste ()); }
  bool guarded_paste () const;
  DeferredPaste *deferred_paste () const;
  void start_paste (std::unique_ptr<DeferredPaste> paste, bool transient);
  //  An interactive paste is on the pointer from the start, not only after the first motion.
  void read_pointer ();
  void show_at_pointer ();
  bool finish_paste (const db::DVector *distance, const db::DCplxTrans *transform);

private:
  virtual bool mouse_press_event (const db::DPoint &p, unsigned int buttons, bool prio);
  virtual bool mouse_click_event (const db::DPoint &p, unsigned int buttons, bool prio);
  virtual bool mouse_move_event (const db::DPoint &p, unsigned int buttons, bool prio);
  virtual bool mouse_double_click_event (const db::DPoint &p, unsigned int buttons, bool prio);
  virtual bool mouse_release_event (const db::DPoint &p, unsigned int /*buttons*/, bool prio);
  virtual bool wheel_event (int delta, bool horizontal, const db::DPoint &p, unsigned int buttons, bool prio);
  virtual bool key_event (unsigned int key, unsigned int buttons);
  virtual bool shortcut_override_event (unsigned int key, unsigned int buttons);
  virtual void drag_cancel ();
  virtual void deactivated ();
  void show_toolbox (bool visible);
  lay::EditorOptionsPage *toolbox_widget ();

  db::DPoint drag_origin (const db::DBox &bbox) const;
  void begin_drag (bool transient);
  bool cancel_unprotected_paste ();
  bool on_selection (const db::DPoint &p);
  bool handle_click (const db::DPoint &p, unsigned int buttons, bool drag_transient, db::Transaction *transaction);

  bool m_dragging;
  bool m_dragging_transient;
  lay::Editables *mp_editables;
  lay::LayoutViewBase *mp_view;
  double m_global_grid;
  db::DPoint m_shift;
  db::DPoint m_mouse_pos;
  std::unique_ptr<db::Transaction> mp_transaction;
};

}

#endif

