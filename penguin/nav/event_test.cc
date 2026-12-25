// SPDX-License-Identifier: GPL-2.0-or-later
// Run KLayout's event tests independently of the full test executable.
#include "tlUnitTest.h"
#include <iostream>

int main ()
{
  const auto &tests = tl::TestRegistrar::instance ()->tests ();
  for (auto *test : tests) {
    if (! test->do_test (true, true)) {
      return 1;
    }
  }
  std::cout << "Event tests passed: " << tests.size () << std::endl;
  return tests.empty ();
}
