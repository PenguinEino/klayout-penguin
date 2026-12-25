// SPDX-License-Identifier: GPL-3.0-or-later
// The redraw thread drops its cell views when a drawing is finished, while the
// user interface copies them (#347). A lost count frees a layout too early.
#include "dbLayout.h"
#include "layLayoutHandle.h"

#include <iostream>
#include <thread>

int main ()
{
  const int steps = 2000000;
  auto *handle = new lay::LayoutHandle (new db::Layout (), "");
  handle->add_ref ();
  // Spare references: a wrong count must be visible here instead of a crash.
  for (int i = 0; i < 2 * steps; ++i) {
    handle->add_ref ();
  }
  auto use = [=] () {
    for (int i = 0; i < steps; ++i) {
      lay::LayoutHandleRef ref (handle);
    }
  };
  std::thread redraw (use);
  use ();
  redraw.join ();
  const int lost = 2 * steps + 1 - handle->get_ref_count ();
  std::cout << "References lost between two threads: " << lost << std::endl;
  return lost != 0;
}
