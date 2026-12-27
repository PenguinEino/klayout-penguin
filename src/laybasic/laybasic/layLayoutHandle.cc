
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

#include "layLayoutHandle.h"

#include "dbEditGuard.h"
#include "dbPropertiesRepository.h"
#include "dbWriter.h"
#include "dbReader.h"
#include "tlFileUtils.h"
#include "tlStaticObjects.h"
#include "tlString.h"

#include <algorithm>

namespace lay
{

// -------------------------------------------------------------

static std::string
filename_for_caption (const std::string &fn)
{
  const char *cp = fn.c_str ();
  const char *cpp = cp + fn.size ();
  while (cpp > cp && cpp [-1] != '\\' && cpp [-1] != '/') {
    --cpp;
  }
  return cpp;
}

// -------------------------------------------------------------
//  LayoutHandle implementation


LayoutHandle::LayoutHandle (db::Layout *layout, const std::string &filename)
  : mp_layout (layout),
    m_ref_count (0),
    m_filename (filename),
    m_dirty (false),
    m_save_scope (SaveScope::Full),
    m_save_options_valid (false)
{
  //  the layout gets held by the LayoutHandle object
  layout->keep ();

  layout->technology_changed_event.add (this, &LayoutHandle::on_technology_changed);

  //  layouts in the managed layouts space participate in spare proxy cleanup
  layout->do_cleanup (true);

  add_file_to_watcher (m_filename);

  if (! m_filename.empty ()) {
    rename (filename_for_caption (m_filename));
  } else {

    //  create a unique new name
    static int nn = 0;

    std::string n;
    do {
      n = tl::sprintf ("L%d", ++nn);
    } while (find (n) != 0);

    m_name = n;
    ms_dict.insert (std::make_pair (n, this));

  }

  mp_layout->hier_changed_event.add (this, &LayoutHandle::layout_changed);
  mp_layout->bboxes_changed_any_event.add (this, &LayoutHandle::layout_changed);
  mp_layout->cell_name_changed_event.add (this, &LayoutHandle::layout_changed);
  mp_layout->prop_ids_changed_event.add (this, &LayoutHandle::layout_changed);
  mp_layout->layer_properties_changed_event.add (this, &LayoutHandle::layout_changed);

  if (tl::verbosity () >= 30) {
    tl::info << "Created layout " << name ();
  }
}

LayoutHandle::~LayoutHandle ()
{
  if (tl::verbosity () >= 30) {
    tl::info << "Deleted layout " << name ();
  }

  delete mp_layout;
  mp_layout = 0;

  if (find (m_name) == this) {
    ms_dict.erase (m_name);
  }

  remove_file_from_watcher (filename ());
}

void
LayoutHandle::remove_file_from_watcher (const std::string &path)
{
#if defined(HAVE_QT)
  file_watcher ().remove_file (path);
#endif
}

void
LayoutHandle::add_file_to_watcher (const std::string &path)
{
#if defined(HAVE_QT)
  file_watcher ().add_file (path);
#endif
}

void
LayoutHandle::on_technology_changed ()
{
  technology_changed_event ();
}

void
LayoutHandle::layout_changed ()
{
  if (auto result = db::EditGuard::history_result_event (mp_layout->manager ())) {
    result->add (this, &LayoutHandle::history_result);
  } else {
    if (! m_dirty && m_save_scope != SaveScope::Uncertain) {
      if (auto rollback = db::EditGuard::rollback_event (*mp_layout)) {
        rollback->add (this, &LayoutHandle::edit_rolled_back);
      }
    }
    m_dirty = true;
  }
}

// An inverse can itself notify observers. A write by one of them need not
// produce a separate change event, even when it survives the rollback.
// Require an exact match, including properties, multiplicity and cell
// ownership. Unrecognised objects or changed order keep the save warning.
static bool same_shape (const db::Shape &a, const db::Shape &b)
{
  if (a.type () != b.type () || a.prop_id () != b.prop_id ()) {
    return false;
  }
  switch (a.type ()) {
  case db::Shape::Box:
  case db::Shape::ShortBox:      return a.box () == b.box ();
  case db::Shape::Polygon:       return a.polygon () == b.polygon ();
  case db::Shape::SimplePolygon: return a.simple_polygon () == b.simple_polygon ();
  case db::Shape::Path:          return a.path () == b.path ();
  case db::Shape::Edge:          return a.edge () == b.edge ();
  case db::Shape::EdgePair:      return a.edge_pair () == b.edge_pair ();
  case db::Shape::Point:         return a.point () == b.point ();
  case db::Shape::Text:
    // StringRef equality only compares pointers, which can share a mutable value.
    return ! a.text ().string_ref () && ! b.text ().string_ref () && a.text () == b.text ();
  default: return false;
  }
}

static bool same_instance (const db::Instance &a, const db::Instance &b)
{
  if (! a.equals (b)) {
    return false;
  }
  if (! a.is_complex ()) {
    return true;
  }
  // Instance equality allows small rotation and scale changes in both
  // individual and array placements. Those differences survive a GDS write.
  auto x = a.complex_trans (), y = b.complex_trans ();
  return x.mag () == y.mag () && x.mcos () == y.mcos () && x.msin () == y.msin ();
}

// GDS2WriterBase drops properties without an unsigned 16-bit attribute
// number and writes values as strings. Check while comparing the rollback,
// without a second pass over the shapes and instances at save time.
static bool integer_key (const tl::Variant &key, long limit)
{
  return (key.is_long () || key.is_ulong () || key.is_longlong () || key.is_ulonglong ()) &&
         key.can_convert_to_long () && key.to_long () >= 0 && key.to_long () <= limit;
}

static bool gds_properties (db::properties_id_type id)
{
  for (const auto &property : db::properties (id)) {
    if (! integer_key (db::property_name (property.first), 65535) || ! db::property_value (property.second).is_a_string ()) {
      return false;
    }
  }
  return true;
}

// OASISWriter preserves integer keys below 32768 as S_GDS_PROPERTY.
// Other keys become names. Two different keys can then have the same name:
// both values survive but the original keys no longer retrieve them separately.
static bool distinct_oasis_keys (db::properties_id_type id, char subst)
{
  const auto &properties = db::properties (id);
  if (properties.size () < 2) {
    return true;
  }
  std::map<std::string, db::property_names_id_type> names;
  for (const auto &property : properties) {
    const auto &key = db::property_name (property.first);
    if (integer_key (key, 32767)) {
      continue;
    }
    const char *p = key.to_string ();
    std::string name;
    if (! subst) {
      name = p;
    } else if (! *p) {
      name += subst;
    } else {
      while (*p) {
        auto c = tl::utf32_from_utf8 (p);
        name += c >= 0x21 && c <= 0x7e ? char (c) : subst;
      }
    }
    auto seen = names.emplace (name, property.first);
    if (! seen.second && seen.first->second != property.first) {
      return false;
    }
  }
  return true;
}

template <class Iter, class Equal, class Saved>
static bool same_items (Iter a, Iter b, Equal equal, const Saved &saved)
{
  for ( ; ! a.at_end () && ! b.at_end (); ++a, ++b) {
    if (! equal (*a, *b) || ! saved ((*a).prop_id ())) {
      return false;
    }
  }
  return a.at_end () && b.at_end ();
}

template <class Saved>
static bool same_layout (const db::Layout &a, const db::Layout &b, const Saved &saved)
{
  if (a.dbu () != b.dbu () || a.prop_id () != b.prop_id () || ! saved (a.prop_id ()) ||
      a.technology_name () != b.technology_name ()) {
    return false;
  }
  // Compare the typed context as written. Variant equality deliberately
  // treats nearby numeric values and some different types as equivalent.
  std::vector<std::string> am, bm;
  if (! a.get_context_info (am) || ! b.get_context_info (bm) || am != bm) {
    return false;
  }
  std::vector<unsigned int> layers;
  for (unsigned int i = 0; i < std::max (a.layers (), b.layers ()); ++i) {
    if (a.is_valid_layer (i) != b.is_valid_layer (i)) {
      return false;
    }
    if (a.is_valid_layer (i)) {
      if (a.get_properties (i) != b.get_properties (i)) {
        return false;
      }
      layers.push_back (i);
    }
  }
  for (db::cell_index_type i = 0; i < std::max (a.cells (), b.cells ()); ++i) {
    if (a.is_valid_cell_index (i) != b.is_valid_cell_index (i)) {
      return false;
    }
    if (! a.is_valid_cell_index (i)) {
      continue;
    }
    const auto &ac = a.cell (i);
    const auto &bc = b.cell (i);
    am.clear ();
    bm.clear ();
    if (ac.prop_id () != bc.prop_id () || ! saved (ac.prop_id ()) || ac.is_ghost_cell () != bc.is_ghost_cell () ||
        ac.is_proxy () != bc.is_proxy () || ac.can_skip_replica () != bc.can_skip_replica () ||
        std::string (a.cell_name (i)) != b.cell_name (i) ||
        ! a.get_context_info (i, am) || ! b.get_context_info (i, bm) || am != bm ||
        ! same_items (ac.begin (), bc.begin (), same_instance, saved)) {
      return false;
    }
    for (auto layer : layers) {
      const auto &as = ac.shapes (layer);
      const auto &bs = bc.shapes (layer);
      if ((! as.empty () || ! bs.empty ()) &&
          ! same_items (as.begin (db::ShapeIterator::All), bs.begin (db::ShapeIterator::All), same_shape, saved)) {
        return false;
      }
    }
  }
  return true;
}

void
LayoutHandle::edit_rolled_back (const db::Layout *before)
{
  // An earlier full save may have subscribed this handle. Keep the actual
  // change notifications if we can no longer rely on that file.
  if (m_save_scope == SaveScope::Uncertain) {
    return;
  }
  if (! before || mp_layout->under_construction ()) {
    m_dirty = true;
    return;
  }
  try {
    // Re-arm coalesced invalidations for the next edit on this layer.
    mp_layout->update ();
    // A save in an untouched sibling tab can also subscribe this handle.
    // Writer omissions may preserve an existing warning, never raise a new one.
    auto saved = [this] (db::properties_id_type id) {
      if (! m_dirty || ! id) {
        return true;
      }
      if (m_save_scope == SaveScope::OASIS) {
        return distinct_oasis_keys (id, m_oasis_substitution);
      }
      return m_save_scope != SaveScope::GDS2 || gds_properties (id);
    };
    m_dirty = ! same_layout (*mp_layout, *before, saved);
  } catch (...) {
    m_dirty = true;
  }
}

void
LayoutHandle::history_result (bool retained)
{
  if (retained) {
    m_dirty = true;
  } else if (! m_dirty) {
    // Invalidation signals are coalesced until update. Re-arm them so the
    // next real change on the same layer still raises the save warning.
    mp_layout->update ();
  }
}

void
LayoutHandle::rename (const std::string &name, bool force)
{
  std::string n (name);

  if (n != m_name) {

    if (force || find (n) == 0) {
      ms_dict.erase (m_name);
      if (tl::verbosity () >= 40) {
        tl::info << "Renamed layout from " << m_name << " to " << n;
      }
      m_name = n;
      ms_dict.insert (std::make_pair (n, this));
      return;
    }

    //  rename using suffix "[u]" where u is a unique index
    int nn = 0;
    int ns = 0x40000000;
    do {
      n = name + tl::sprintf ("[%d]", nn + ns);
      if (find (n) != 0) {
        nn += ns;
      }
      ns /= 2;
    } while (ns > 0);

    n = name + tl::sprintf ("[%d]", nn + 1);

    if (tl::verbosity () >= 40) {
      tl::info << "Renamed layout from " << m_name << " to " << n;
    }

    if (find (m_name) == this) {
      ms_dict.erase (m_name);
    }

    m_name = n;
    ms_dict.insert (std::make_pair (n, this));
    return;

  }
}

db::Layout &
LayoutHandle::layout () const
{
  return *mp_layout;
}

void
LayoutHandle::set_filename (const std::string &fn)
{
  remove_file_from_watcher (m_filename);
  m_filename = fn;
  add_file_to_watcher (m_filename);
}

const std::string &
LayoutHandle::filename () const
{
  return m_filename;
}

const std::string &
LayoutHandle::name () const
{
  return m_name;
}

void
LayoutHandle::add_ref ()
{
  if (tl::verbosity () >= 50) {
    tl::info << "Add reference to " << m_name;
  }
  ++m_ref_count;
}

void
LayoutHandle::remove_ref ()
{
  if (tl::verbosity () >= 50) {
    tl::info << "Remove reference from " << m_name;
  }
  if (m_ref_count.fetch_sub (1) <= 1) {
    //  not nice, but hopefully we can do so:
    delete this;
  }
}

const std::string &
LayoutHandle::tech_name () const
{
  static std::string s_empty;
  return mp_layout ? mp_layout->technology_name () : s_empty;
}

const db::Technology *
LayoutHandle::technology () const
{
  return mp_layout ? mp_layout->technology () : 0;
}

void
LayoutHandle::apply_technology (const std::string &tn)
{
  set_tech_name (tn);
  apply_technology_event ();
  apply_technology_with_sender_event (this);
}

void
LayoutHandle::set_tech_name (const std::string &tn)
{
  if (mp_layout && tn != tech_name ()) {
    mp_layout->set_technology_name (tn);
  }
}

LayoutHandle *
LayoutHandle::find (const std::string &name)
{
  std::map <std::string, LayoutHandle *>::const_iterator h = ms_dict.find (name);
  if (h == ms_dict.end ()) {
    return 0;
  } else {
    return h->second;
  }
}

LayoutHandle *
LayoutHandle::find_layout (const db::Layout *layout)
{
  for (auto h = ms_dict.begin (); h != ms_dict.end (); ++h) {
    if (h->second->mp_layout == layout) {
      return h->second;
    }
  }
  return 0;
}

void
LayoutHandle::get_names (std::vector <std::string> &names)
{
  names.clear ();
  names.reserve (ms_dict.size ());
  for (std::map <std::string, LayoutHandle *>::const_iterator h = ms_dict.begin (); h != ms_dict.end (); ++h) {
    names.push_back (h->first);
  }
}

void
LayoutHandle::set_save_options (const db::SaveLayoutOptions &options, bool valid)
{
  m_save_options = options;
  m_save_options_valid = valid;
}

// Inspect only the writer settings and the cells. A successful explicit
// save always clears the indicator, even when it cannot be used to prove
// that the layout after a later rollback is still saved.
static bool complete_save (const db::Layout &layout, const db::SaveLayoutOptions &options, char &oasis_substitution)
{
  const bool gds = options.format () == "GDS2";
  if ((! gds && options.format () != "OASIS") || ! options.selects_all_cells_and_layers () ||
      options.dont_write_empty_cells () || ! options.write_context_info () || options.scale_factor () != 1.0 ||
      (options.dbu () != 0.0 && options.dbu () != layout.dbu ())) {
    return false;
  }

  bool cell_properties = true;
  size_t limit = std::string::npos;
  // Query the installed stream plugin without linking laybasic against it.
  db::SaveLayoutOptions copy (options);
  if (gds) {
    if (layout.prop_id () && ! copy.get_option_by_name ("gds2_write_file_properties").to_bool ()) {
      return false;
    }
    cell_properties = copy.get_option_by_name ("gds2_write_cell_properties").to_bool ();
    limit = std::max (8u, copy.get_option_by_name ("gds2_max_cellname_length").to_uint ());
  } else {
    auto subst = copy.get_option_by_name ("oasis_substitution_char").to_stdstring ();
    if (subst.size () > 1) {
      return false;
    }
    oasis_substitution = subst.empty () ? 0 : subst[0];
  }
  for (auto i = layout.begin (); i != layout.end (); ++i) {
    if (gds && i->prop_id () && ! cell_properties) {
      return false;
    }
    // GDS and OASIS both substitute spaces and non-ASCII bytes in names.
    const std::string name (layout.cell_name (i->cell_index ()));
    if (name.empty () || name.size () > limit ||
        std::any_of (name.begin (), name.end (), [] (unsigned char c) { return c < 0x21 || c > 0x7e; })) {
      return false;
    }
  }
  return true;
}

void
LayoutHandle::save_as (const std::string &fn, tl::OutputStream::OutputStreamMode om, const db::SaveLayoutOptions &options, bool update, int keep_backups)
{
  // Observer transactions temporarily clear Manager::replaying (). The
  // history result stays pending through both callbacks and any inverse.
  // Refuse before changing the file watcher, save metadata or output file.
  if (db::EditGuard::history_result_event (mp_layout->manager ())) {
    throw tl::Exception (tl::to_string (tr ("Cannot save a layout during guarded history replay")));
  }

  if (update) {

    //  We must not load with the original options after we have saved the file - hence we reset the
    //  reader options.
    m_load_options = db::LoadLayoutOptions ();

    remove_file_from_watcher (filename ());

    // The new destination remains associated even if opening or writing it
    // fails. Only a successful full save can restore the rollback baseline.
    m_save_scope = SaveScope::Uncertain;
    rename (filename_for_caption (fn));

    //  NOTE: we don't use set_filename since this would re-attach the file watcher
    m_filename = fn;

  }

  try {

    {
      //  The write needs to be finished before the file watcher gets the new modification time
      db::Writer writer (options);
      tl::OutputStream stream (fn, om, false, keep_backups);
      try {
        writer.write (*mp_layout, stream);
      } catch (...) {
        stream.reject ();
        throw;
      }
    }

    // Invalidate only the rollback baseline of any other handle for this
    // file. Cloned views share one handle. A cell export (update == false)
    // can supersede even its own source file without updating the document.
    for (const auto &entry : ms_dict) {
      auto handle = entry.second;
      if ((! update || handle != this) && ! handle->filename ().empty () && tl::is_same_file (handle->filename (), fn)) {
        handle->m_save_scope = SaveScope::Uncertain;
      }
    }

    if (update) {
      add_file_to_watcher (filename ());
      try {
        if (complete_save (*mp_layout, options, m_oasis_substitution)) {
          m_save_scope = options.format () == "GDS2" ? SaveScope::GDS2 : SaveScope::OASIS;
        }
      } catch (...) {
        // The save succeeded even if its plugin settings are unavailable.
      }
      if (m_save_scope != SaveScope::Uncertain) {
        if (auto rollback = db::EditGuard::rollback_event (*mp_layout, true)) {
          rollback->add (this, &LayoutHandle::edit_rolled_back);
        }
      }
      m_dirty = false;
    }

  } catch (...) {

    if (update) {
      add_file_to_watcher (filename ());
    }

    throw;

  }
}

db::LayerMap
LayoutHandle::load (const db::LoadLayoutOptions &options, const std::string &technology)
{
  m_load_options = options;
  m_save_options = db::SaveLayoutOptions ();
  m_save_options_valid = false;

  set_tech_name (technology);

  tl::InputStream stream (m_filename);
  db::Reader reader (stream);
  db::LayerMap new_lmap = reader.read (layout (), m_load_options);

  //  If there is no technology given and the reader reports one, use this one
  if (technology.empty ()) {
    std::string tech_from_reader = layout ().technology_name ();
    if (! tech_from_reader.empty ()) {
      set_tech_name (tech_from_reader);
    }
  }

  //  Update the file's data:
  remove_file_from_watcher (filename ());
  add_file_to_watcher (filename ());

  m_save_options.set_format (reader.format ());
  m_save_scope = SaveScope::Full;
  m_dirty = false;
  return new_lmap;
}

db::LayerMap
LayoutHandle::load ()
{
  m_load_options = db::LoadLayoutOptions ();
  m_save_options = db::SaveLayoutOptions ();
  m_save_options_valid = false;

  set_tech_name (std::string ());

  tl::InputStream stream (m_filename);
  db::Reader reader (stream);
  db::LayerMap new_lmap = reader.read (layout (), m_load_options);

  //  Attach the technology from the reader if it reports one
  std::string tech_from_reader = layout ().technology_name ();
  if (! tech_from_reader.empty ()) {
    set_tech_name (tech_from_reader);
  }

  //  Update the file's data:
  remove_file_from_watcher (filename ());
  add_file_to_watcher (filename ());

  m_save_options.set_format (reader.format ());
  m_save_scope = SaveScope::Full;
  m_dirty = false;
  return new_lmap;
}

#if defined(HAVE_QT)
tl::FileSystemWatcher &
LayoutHandle::file_watcher ()
{
  if (! mp_file_watcher) {
    mp_file_watcher = new tl::FileSystemWatcher ();
    tl::StaticObjects::reg (&mp_file_watcher);
  }
  return *mp_file_watcher;
}

tl::FileSystemWatcher *LayoutHandle::mp_file_watcher = 0;
#endif

std::map <std::string, LayoutHandle *> LayoutHandle::ms_dict;

// -------------------------------------------------------------
//  LayoutHandleRef implementation

LayoutHandleRef::LayoutHandleRef ()
  : mp_handle (0)
{
  // .. nothing yet ..
}

LayoutHandleRef::LayoutHandleRef (LayoutHandle *h)
  : mp_handle (0)
{
  set (h);
}

LayoutHandleRef::LayoutHandleRef (const LayoutHandleRef &r)
  : mp_handle (0)
{
  set (r.mp_handle);
}

LayoutHandleRef::~LayoutHandleRef ()
{
  set (0);
}

bool
LayoutHandleRef::operator== (const LayoutHandleRef &r) const
{
  return mp_handle == r.mp_handle;
}

LayoutHandleRef &
LayoutHandleRef::operator= (const LayoutHandleRef &r)
{
  if (&r != this) {
    set (r.mp_handle);
  }
  return *this;
}

void
LayoutHandleRef::set (LayoutHandle *h)
{
  if (mp_handle == h) {
    return;
  }

  if (mp_handle) {
    mp_handle->remove_ref ();
    mp_handle = 0;
  }
  mp_handle = h;
  if (mp_handle) {
    mp_handle->add_ref ();
  }
}

LayoutHandle *
LayoutHandleRef::operator-> () const
{
  return mp_handle;
}

LayoutHandle *
LayoutHandleRef::get () const
{
  return mp_handle;
}

}
