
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


#include "dbObject.h"
#include "dbEditGuard.h"
#include "dbLayout.h"
#include <algorithm>
#include "dbStatic.h"
#include "tlException.h"
#include "tlAssert.h"
#include "tlProgress.h"
#include "tlLog.h"

#include <cstdio>
#include <map>
#include <memory>
#include <optional>

namespace db
{

// Guards are only used by interactive editors. Do not change the Manager
// object layout: other plugins can link against the unmodified database ABI.
static thread_local std::vector<EditGuard *> s_guards;

// Keep the identities of the validators that took the before-edit snapshot.
// An empty ID list marks a lost guard, even if another object reuses its ID.
struct PreparedEdit
{
  explicit PreparedEdit (const std::vector<Manager::ident_t> &guards) : ids (guards) { }

  std::vector<Manager::ident_t> ids;
  std::optional<Manager::ident_t> preparing;
  // The transaction owns the copies, never the observer. Releasing any
  // prepared identity invalidates access even if another guard reuses its ID.
  std::map<tl::id_type, std::unique_ptr<const Layout>> copies;
  std::map<Manager::ident_t, tl::id_type> snapshots;

  struct SavePoint {
    tl::event<const Layout *> rolled_back;
    bool saved = false;
    std::unique_ptr<const Layout> copy;
  };
  std::map<tl::id_type, SavePoint> save_points;

  void notify_rollback (bool complete)
  {
    auto points = std::move (save_points);
    for (auto &entry : points) {
      auto &point = entry.second;
      auto before = copies.find (entry.first);
      auto baseline = point.saved || before == copies.end () ? point.copy.get () : before->second.get ();
      point.rolled_back (complete ? baseline : nullptr);
    }
  }
};

static thread_local std::map<Manager *, PreparedEdit> s_prepared;

static std::unique_ptr<const Layout> detached_copy (const Layout &layout)
{
  // The copy constructor would attach to the live undo manager.
  auto copy = std::make_unique<Layout> ();
  *copy = layout;
  return copy;
}

tl::event<const Layout *> *EditGuard::rollback_event (const Layout &layout, bool saved)
{
  auto m = layout.manager ();
  auto edit = s_prepared.find (m);
  if (edit == s_prepared.end () || history_applied_event (m) || (! saved && ! m->transacting ())) {
    return nullptr;
  }

  auto &point = edit->second.save_points [tl::id_of (&layout)];
  if (saved) {
    // A save can affect just one of several layouts on this manager.
    // A save from inside an inverse operation may see a partial result.
    point.saved = true;
    point.copy.reset ();
    if (! m->replaying ()) {
      try {
        point.copy = detached_copy (layout);
      } catch (...) {
        // Keep the warning if the saved state cannot be established.
      }
    }
  }
  return &point.rolled_back;
}

void EditGuard::capture_layout (const Layout &layout)
{
  auto it = s_prepared.find (manager ());
  if (it == s_prepared.end () || it->second.ids.empty () || it->second.preparing != id ()
      || layout.manager () != manager () || it->second.snapshots.count (id ())) {
    throw tl::Exception ("Request one watched layout snapshot during edit or history preparation");
  }

  const auto key = tl::id_of (&layout);
  auto &copy = it->second.copies [key];
  if (! copy) {
    copy = detached_copy (layout);
  }
  it->second.snapshots.emplace (id (), key);
}

const Layout *EditGuard::snapshot () const
{
  auto it = s_prepared.find (manager ());
  if (it == s_prepared.end () || it->second.ids.empty ()) {
    return nullptr;
  }
  const auto &snapshots = it->second.snapshots;
  auto found = snapshots.find (id ());
  return found == snapshots.end () ? nullptr : it->second.copies.at (found->second).get ();
}

// Callbacks may edit other managers. Only the outer commit owns this
// manager's pending transaction, even if a script catches the exception.
static thread_local std::map<Manager *, size_t> s_validating;

struct ValidationScope
{
  Manager *manager;
  explicit ValidationScope (Manager *m) : manager (m) { s_validating.emplace (m, 0); }
  ~ValidationScope () { s_validating.erase (manager); }
};

static void reject_reentry (Manager *m)
{
  if (s_validating.count (m)) {
    s_prepared.at (m).ids.clear ();
    throw tl::Exception ("Cannot change transactions while validating an edit");
  }
  if (! m->transacting () && s_prepared.count (m)) {
    s_prepared.at (m).ids.clear ();
    throw tl::Exception ("Cannot change transactions while preparing an edit");
  }
}

bool EditGuard::protection_intact (db::Manager *m)
{
  auto it = s_prepared.find (m);
  return it != s_prepared.end () && ! it->second.ids.empty ();
}

tl::event<db::Manager *> &EditGuard::transaction_finished_event ()
{
  static thread_local tl::event<db::Manager *> finished;
  return finished;
}

tl::event<db::Manager *> &EditGuard::transaction_interrupted_event ()
{
  static thread_local tl::event<db::Manager *> interrupted;
  return interrupted;
}

tl::event<db::Manager *, EditGuard::HistoryFinishers *> &EditGuard::history_start_event ()
{
  static thread_local tl::event<db::Manager *, HistoryFinishers *> starting;
  return starting;
}

EditGuard::EditGuard ()
{
  s_guards.push_back (this);
}

EditGuard::~EditGuard ()
{
  auto it = std::find (s_guards.begin (), s_guards.end (), this);
  if (it != s_guards.end ()) {
    s_guards.erase (it);
  }
}

bool EditGuard::attached (db::Manager *m)
{
  for (auto guard : s_guards) {
    if (guard->manager () == m) {
      return true;
    }
  }
  return false;
}

// Script callbacks can destroy guards or grow the registry. Never keep a
// registry iterator or a guard pointer across a callback.
static std::vector<Manager::ident_t> guard_ids (Manager *m)
{
  std::vector<Manager::ident_t> ids;
  for (auto guard : s_guards) {
    if (guard->manager () == m) {
      ids.push_back (guard->id ());
    }
  }
  return ids;
}

void EditGuard::prepare (db::Manager *m)
{
  // before_edit runs before m_opened is set. A nested transaction would
  // consume the outer preparation and discard its saved redo branch.
  auto pending = s_prepared.find (m);
  if (pending != s_prepared.end ()) {
    pending->second.ids.clear ();
    throw tl::Exception ("Cannot start a transaction while preparing an edit");
  }

  auto ids = guard_ids (m);
  if (ids.empty ()) {
    return;
  }

  // Track releases before the first callback, including those of guards
  // whose turn has not come yet. release_object invalidates the whole set.
  s_prepared.emplace (m, ids);
  try {
    for (auto id : ids) {
      if (! protection_intact (m)) {
        break;
      }
      auto guard = dynamic_cast<EditGuard *> (m->object_by_id (id));
      if (! guard) {
        s_prepared.at (m).ids.clear ();
        break;
      }
      s_prepared.at (m).preparing = id;
      guard->before_edit ();
      s_prepared.at (m).preparing.reset ();
    }
  } catch (...) {
    s_prepared.erase (m);
    throw;
  }
}

void EditGuard::notify_rollback (db::Manager *m)
{
  // Selected shape handles may now point at unrelated objects. The native
  // undo has completed, so it is safe for clients to drop those selections.
  for (auto id : guard_ids (m)) {
    if (auto guard = dynamic_cast<EditGuard *> (m->object_by_id (id))) {
      try {
        guard->rolled_back ();
      } catch (...) {
        tl::warn << "Failed to refresh selection after a rejected edit";
      }
    }
  }
}

bool EditGuard::accepts (db::Manager *m, const std::string &description)
{
  // Transaction destructors also call commit. Never let script exceptions
  // escape a destructor or turn a failed inspection into an accepted edit.
  try {
    auto ids = guard_ids (m);
    auto prepared = s_prepared.find (m);
    if (prepared == s_prepared.end ()) {
      return ids.empty ();
    }
    if (prepared->second.ids.empty () || prepared->second.ids != ids) {
      return false;
    }
    ValidationScope scope (m);
    auto &generation = s_validating.at (m);
    std::vector<size_t> checked;
    for (auto id : ids) {
      auto guard = dynamic_cast<EditGuard *> (m->object_by_id (id));
      if (! guard || ! guard->validate (description) || ! protection_intact (m) || guard_ids (m) != ids) {
        return false;
      }
      checked.push_back (generation);
    }
    const auto final_generation = generation;
    for (size_t i = 0; i < ids.size (); ++i) {
      auto guard = dynamic_cast<EditGuard *> (m->object_by_id (ids[i]));
      if (! guard || ! guard->validate_final (description, checked[i] != final_generation)
          || generation != final_generation || ! protection_intact (m) || guard_ids (m) != ids) {
        return false;
      }
    }
    return true;
  } catch (...) {
    tl::warn << "Edit validation failed, cancelling transaction";
    return false;
  }
}

Manager::Manager (bool enabled)
  : m_transactions (),
    m_current (m_transactions.begin ()), 
    m_opened (false), m_replay (false),
    m_enabled (enabled)
{
  //  .. nothing yet ..
}

Manager::~Manager ()
{
  clear ();

  for (std::vector<db::Object *>::const_iterator obj = m_id_table.begin (); obj != m_id_table.end (); ++obj)
  {
    if (*obj) {
      (*obj)->manager (0);
    }
  }

  m_id_table.clear ();
  m_unused_ids.clear ();
}

db::Object *
Manager::object_by_id (ident_t id)
{
  if (id >= m_id_table.size ()) {
    return 0;
  } else {
    return m_id_table [id];
  }
}

void 
Manager::release_object (ident_t id)
{
  // A guard can detach in before_edit, before m_opened is set.
  auto it = s_prepared.find (this);
  if (it != s_prepared.end ()) {
    auto &ids = it->second.ids;
    if (std::find (ids.begin (), ids.end (), id) != ids.end ()) {
      ids.clear ();
    }
  }
  m_id_table [id] = 0;
  m_unused_ids.push_back (id);
}

Manager::ident_t 
Manager::next_id (db::Object *obj)
{
  if (m_unused_ids.size () > 0) {
    ident_t id = m_unused_ids.back ();
    m_unused_ids.pop_back ();
    m_id_table [id] = obj;
    return id;
  } else {
    m_id_table.push_back (obj);
    return ident_t (m_id_table.size ()) - 1;
  }
}

void
Manager::clear ()
{
  reject_reentry (this);
  tl_assert (! m_replay);
  bool was_open = m_opened;
  m_opened = false;
  erase_transactions (m_transactions.begin (), m_transactions.end ());
  m_current = m_transactions.begin ();
  if (was_open) {
    s_prepared.erase (this);
    EditGuard::transaction_finished_event () (this);
  }
}

void
Manager::erase_transactions (transactions_t::iterator from, transactions_t::iterator to)
{
  for (transactions_t::iterator i = from; i != to; ++i) {
    for (operations_t::iterator o = i->first.begin (); o != i->first.end (); ++o) {
      delete o->second;
    }
  }
  m_transactions.erase (from, to);
}

Manager::transaction_id_t 
Manager::transaction (const std::string &description, transaction_id_t join_with)
{
  reject_reentry (this);
  if (m_enabled) {

    if (m_opened) {
      EditGuard::transaction_interrupted_event () (this);
    }

    //  close transactions that are still open (was an assertion before)
    if (m_opened) {
      tl::warn << tl::to_string (tr ("Transaction still opened: ")) << m_current->second;
      commit ();
    }

    tl_assert (! m_replay);

    // A second edit can start immediately after undo, before the UI has
    // received any deferred geometry notifications.
    EditGuard::prepare (this);
    // Keep guarded operations isolated. Cancelling a joined transaction
    // would also remove the earlier, already validated edit.
    if (s_prepared.count (this)) {
      // Keep a possible redo branch alive until the guard actually accepts
      // the new operation. List insertion preserves existing iterators.
      try {
        m_current = m_transactions.insert (m_current, transaction_t (operations_t (), description));
      } catch (...) {
        s_prepared.erase (this);
        throw;
      }
      m_opened = true;
      return reinterpret_cast<transaction_id_t> (& *m_current);
    }
    if (! m_transactions.empty () && reinterpret_cast<transaction_id_t> (& m_transactions.back ()) == join_with) {
      if (! description.empty ()) {
        m_transactions.back ().second = description;
      }
    } else {
      //  delete all following transactions and add a new one
      erase_transactions (m_current, m_transactions.end ());
      m_transactions.push_back (transaction_t (operations_t (), description));
    }
    m_current = m_transactions.end ();
    --m_current;
    m_opened = true;
  
  }

  size_t id = m_transactions.empty () ? 0 : reinterpret_cast<transaction_id_t> (& m_transactions.back ());
  return id;
}

Manager::transaction_id_t 
Manager::last_transaction_id () const
{
  if (m_opened) {
    return reinterpret_cast<transaction_id_t> (& *m_current);
  }
  return m_transactions.empty () ? 0 : reinterpret_cast<transaction_id_t> (& m_transactions.back ());
}

Manager::transaction_id_t
Manager::transaction_id_for_undo () const
{
  transactions_t::iterator c = m_current;
  if (c == m_transactions.begin ()) {
    return 0;
  } else {
    --c;
    return reinterpret_cast<transaction_id_t> (c.operator-> ());
  }
}

Manager::transaction_id_t
Manager::transaction_id_for_redo () const
{
  if (m_current == m_transactions.end ()) {
    return 0;
  } else {
    return reinterpret_cast<transaction_id_t> (m_current.operator-> ());
  }
}

Manager::transaction_id_t
Manager::join_undo (transaction_id_t previous, transaction_id_t current)
{
  reject_reentry (this);
  tl_assert (! m_opened && ! m_replay);
  if (previous && current && transaction_id_for_undo () == current) {
    auto item = std::prev (m_current);
    if (item != m_transactions.begin ()) {
      auto prior = std::prev (item);
      if (reinterpret_cast<transaction_id_t> (&*prior) == previous) {
        prior->first.splice (prior->first.end (), item->first);
        m_transactions.erase (item);
        return previous;
      }
    }
  }
  return current;
}

void
Manager::cancel ()
{
  reject_reentry (this);
  //  equivalent to commit and undo. But takes care that an empty commit is not followed by undo
  //  (which would undo the previous transaction!)
  if (m_enabled) {

    tl_assert (m_opened);
    tl_assert (! m_replay);
    m_opened = false;

    if (m_current->first.begin () != m_current->first.end ()) {
      // Rollback is unconditional, even if validation lost its guard.
      m_replay = true;
      bool complete = false;
      try {
        apply_operations (m_current->first, true);
        complete = true;
      } catch (...) {
        // A failed inverse must not restore a saved layout indicator.
      }
      auto edit = s_prepared.find (this);
      if (edit != s_prepared.end ()) {
        edit->second.notify_rollback (complete);
      }
      m_replay = false;
      if (! complete) {
        s_prepared.erase (this);
        clear ();
        EditGuard::transaction_finished_event () (this);
        return;
      }
    }

    // Cancel only the pending transaction. A guarded edit rejected after
    // undo must leave the previous redo operation accessible.
    auto next = std::next (m_current);
    erase_transactions (m_current, next);
    m_current = next;
    s_prepared.erase (this);
    EditGuard::transaction_finished_event () (this);

  }
}

void 
Manager::commit ()
{
  reject_reentry (this);
  if (m_enabled) {

    tl_assert (m_opened);
    tl_assert (! m_replay);
    if (! m_current->first.empty () && ! EditGuard::accepts (this, m_current->second)) {
      cancel ();
      EditGuard::notify_rollback (this);
      return;
    }
    m_opened = false;

    //  delete transactions that are empty
    if (m_current->first.begin () != m_current->first.end ()) {
      ++m_current;
      erase_transactions (m_current, m_transactions.end ());
      m_current = m_transactions.end ();
    } else {
      auto next = std::next (m_current);
      erase_transactions (m_current, next);
      m_current = next;
    }
    s_prepared.erase (this);
    EditGuard::transaction_finished_event () (this);

  }
}

void
Manager::undo ()
{
  replay (true);
}

void
Manager::redo ()
{
  replay (false);
}

static bool inspect_history (Manager *m, const std::vector<Manager::ident_t> &ids, bool before, bool undo)
{
  try {
    for (auto id : ids) {
      auto guard = dynamic_cast<EditGuard *> (m->object_by_id (id));
      if (before) {
        s_prepared.at (m).preparing = id;
      }
      const bool ok = guard && guard->history (before, undo);
      s_prepared.at (m).preparing.reset ();
      if (! ok || ! EditGuard::protection_intact (m)
          || s_validating.at (m) != 0 || guard_ids (m) != ids) {
        return false;
      }
    }
    return true;
  } catch (...) {
    tl::warn << "History validation failed, refusing replay";
    return false;
  }
}

bool
Manager::check_history (const std::vector<ident_t> &ids, bool before, bool undo)
{
  // Geometry methods only queue inverse operations while transacting. Give
  // callbacks a private, uncommittable transaction so even a write followed
  // by an exception can be reversed without joining the replayed item.
  ValidationScope scope (this);
  auto cursor = m_current;
  m_current = m_transactions.insert (cursor, transaction_t ());
  m_replay = false;
  m_opened = true;
  bool accepted = inspect_history (this, ids, before, undo);
  m_opened = false;
  m_replay = true;
  if (! m_current->first.empty ()) {
    apply_operations (m_current->first, true);
    accepted = false;
  }
  erase_transactions (m_current, cursor);
  m_current = cursor;
  return accepted;
}

// Separate pending notifications allow an observer to replay another manager.
struct HistoryEvents
{
  std::optional<tl::event<bool>> result;
  tl::Event applied;
};

static thread_local std::map<Manager *, HistoryEvents> s_history_events;

tl::event<bool> *EditGuard::history_result_event (Manager *manager)
{
  auto it = s_history_events.find (manager);
  return it == s_history_events.end () || ! it->second.result ? nullptr : &*it->second.result;
}

tl::Event *EditGuard::history_applied_event (Manager *manager)
{
  auto it = s_history_events.find (manager);
  return it == s_history_events.end () ? nullptr : &it->second.applied;
}

void
Manager::replay (bool undo)
{
  reject_reentry (this);
  if (m_current == (undo ? m_transactions.begin () : m_transactions.end ())) {
    return;
  }
  tl_assert (! m_opened && ! m_replay);

  auto item = undo ? std::prev (m_current) : m_current;
  auto ids = guard_ids (this);
  auto &events = s_history_events [this];
  if (! ids.empty ()) {
    s_prepared.emplace (this, ids);
    events.result.emplace ();
  }
  EditGuard::HistoryFinishers finish;
  bool retained = false;
  bool failed = false;
  m_replay = true;
  try {
    if (! ids.empty ()) {
      EditGuard::history_start_event () (this, &finish);
    }
    if (ids.empty () || check_history (ids, true, undo)) {
      apply_operations (item->first, undo);
      if (ids.empty () || check_history (ids, false, undo)) {
        m_current = undo ? item : std::next (item);
        retained = true;
      } else {
        // Keep both branches and their IDs. Restore the operation flags as
        // well as the geometry before allowing another history request.
        apply_operations (item->first, ! undo);
      }
    }
  } catch (...) {
    // A failed inverse may have left partial changes. Keep the save warning.
    failed = true;
  }
  if (events.result) {
    (*events.result) (retained || failed);
  }
  auto completed = s_history_events.extract (this);
  m_replay = false;
  s_prepared.erase (this);
  if (failed) {
    clear ();
  } else if (retained) {
    completed.mapped ().applied ();
  }
  for (auto &notify : finish) {
    notify (retained || failed);
  }
}

void
Manager::apply_operations (operations_t &operations, bool undo)
{
  tl::RelativeProgress progress (tl::to_string (undo ? tr ("Undoing") : tr ("Redoing")), operations.size (), 10);
  auto it = undo ? operations.end () : operations.begin ();
  while (it != (undo ? operations.begin () : operations.end ())) {
    auto o = undo ? --it : it++;
    tl_assert (o->second->is_done () == undo);
    db::Object *obj = object_by_id (o->first);
    tl_assert (obj != 0);
    if (undo) {
      obj->undo (o->second);
    } else {
      obj->redo (o->second);
    }
    o->second->set_done (! undo);
    ++progress;
  }
}

std::pair<bool, std::string>
Manager::available_undo () const
{
  if (m_opened || m_current == m_transactions.begin ()) {
    return std::make_pair (false, std::string (""));
  } else {
    transactions_t::const_iterator t = m_current;
    --t;
    return std::make_pair (true, t->second);
  }
}

std::pair<bool, std::string> 
Manager::available_redo () const
{
  if (m_opened || m_current == m_transactions.end ()) {
    return std::make_pair (false, std::string (""));
  } else {
    return std::make_pair (true, m_current->second);
  }
}

int
Manager::available_undo_items ()
{
  if (m_opened) {
    return 0;
  }

  int n = 0;
  for (auto i = m_current; i != m_transactions.begin (); --i) {
    ++n;
  }
  return n;
}

int
Manager::available_redo_items ()
{
  if (m_opened) {
    return 0;
  }

  int n = 0;
  for (auto i = m_current; i != m_transactions.end (); ++i) {
    ++n;
  }
  return n;
}

std::string
Manager::undo_or_redo_item (int delta) const
{
  if (delta < 0) {

    auto i = m_current;
    while (delta < 0) {
      if (i == m_transactions.begin ()) {
        return std::string ();
      }
      ++delta;
      --i;
    }

    return i->second;

  } else {

    auto i = m_current;
    while (delta > 0) {
      if (i == m_transactions.end ()) {
        return std::string ();
      }
      --delta;
      ++i;
    }

    if (i == m_transactions.end ()) {
      return std::string ();
    } else {
      return i->second;
    }

  }
}


db::Op *
Manager::last_queued (db::Object *object) 
{
  tl_assert (m_opened);
  tl_assert (! m_replay);

  // Keep shape inserts from silently extending a previous validator's op.
  if (object && s_validating.count (this)) {
    return 0;
  }
  if (m_current == m_transactions.end () || m_current->first.empty () || (object && m_current->first.back ().first != object->id ())) {
    return 0;
  } else {
    return m_current->first.back ().second;
  }
}

void 
Manager::queue (db::Object *object, db::Op *op)
{
  tl_assert (! m_replay);

  //  when not open, ignore that call
  if (! m_opened) {
    delete op;
  } else {

    //  implicitly call redo if the operation was not in done state before.
    if (! op->is_done ()) {
      object->redo (op);
      op->set_done (true);
    }

    m_current->first.push_back (std::make_pair (object->id (), op));
    auto validating = s_validating.find (this);
    if (validating != s_validating.end ()) {
      ++validating->second;
    }

  }
}


} // namespace db

