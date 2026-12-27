// SPDX-License-Identifier: GPL-3.0-or-later
/* KLayout Penguin, GPL-2.0-or-later. */
#ifndef HDR_dbEditGuard
#define HDR_dbEditGuard

#include "dbObject.h"
#include "tlEvents.h"
#include <functional>
#include <vector>

namespace db
{

class Layout;

/** Validation on the owning editor thread. Only validate() may append
 *  derived geometry to the pending transaction, and must check the result.
 *  Never change guard membership or reenter the manager. The manager detaches
 *  its objects on destruction, so a script may safely outlive the window.
 */
class DB_PUBLIC EditGuard : public db::Object
{
public:
  EditGuard ();
  ~EditGuard () override;

  void capture_layout (const db::Layout &layout);
  const db::Layout *snapshot () const;
  virtual void before_edit () = 0;
  static void prepare (db::Manager *manager);
  virtual bool validate (const std::string &description) = 0;
  static bool accepts (db::Manager *manager, const std::string &description);
  // Read-only inspection on both sides of a history step. Unlike validate,
  // this must never append derived operations or change the live layout.
  virtual bool history (bool /*before*/, bool /*undo*/) { return true; }
  virtual void rolled_back () = 0;
  // Read-only. "changed" means another validator appended operations
  // after this guard returned. Never repeat a mutating callback.
  virtual bool validate_final (const std::string &, bool) { return true; }
  static void notify_rollback (db::Manager *manager);
  // Every guard that prepared the pending transaction must still be attached.
  static bool protection_intact (db::Manager *manager);
  static bool attached (db::Manager *manager);

  // Suspend borrowed object handles before a guarded replay. Finishers
  // receive false only on clean refusal, when rebinding is safe.
  using HistoryFinishers = std::vector<std::function<void (bool)>>;
  static tl::event<db::Manager *, HistoryFinishers *> &history_start_event ();

  // During guarded replay only. Touched layouts defer their save indicators
  // until this event reports whether the replay was retained.
  static tl::event<bool> *history_result_event (db::Manager *manager);

  // An initially clean layout may recover its save state after reversal.
  // Compare against the last successful save, or the pre-edit snapshot
  // when there was none. A null baseline means the result is uncertain.
  static tl::event<const Layout *> *rollback_event (const Layout &layout, bool saved = false);

  // During Undo/Redo, including direct Manager calls. Fires only after an
  // accepted step is complete, when observers may inspect the final layout.
  // There is no such event during rollback of an open transaction.
  static tl::Event *history_applied_event (db::Manager *manager);

  // A transaction is about to begin while another one is still open, which
  // commits the open one. Its owner can cancel it here instead.
  static tl::event<db::Manager *> &transaction_interrupted_event ();

  // Observers should only schedule deferred work, never start another edit.
  static tl::event<db::Manager *> &transaction_finished_event ();
};

}
#endif
