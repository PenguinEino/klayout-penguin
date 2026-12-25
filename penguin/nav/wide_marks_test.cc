// SPDX-License-Identifier: GPL-3.0-or-later
//  Wide shapes are drawn without visiting the empty scanlines. The image must stay the one that follows from the
//  definition: a source pixel covers a square or a cross around it, and a later operation covers an earlier one.

#include "layBitmap.h"
#include "layBitmapsToImage.h"
#include "layDitherPattern.h"
#include "layLineStyles.h"
#include "layViewOp.h"
#include "tlPixelBuffer.h"

#include <cstdio>
#include <memory>
#include <random>
#include <vector>

struct Plane
{
  std::vector<std::pair<int, int> > points;
  tl::color_t color;
  lay::ViewOp::Shape shape;
  int width;
};

int main ()
{
  std::mt19937 rnd (185);
  auto pick = [&rnd] (int a, int b) { return a + int (rnd () % unsigned (b - a + 1)); };
  lay::DitherPattern dither;
  lay::LineStyles styles;
  long drawn = 0;

  for (int round = 0; round < 400; ++round) {

    const int w = pick (1, 150), h = pick (1, 120);
    const bool transparent = round % 2 != 0;
    std::vector<Plane> planes;
    std::vector<std::unique_ptr<lay::Bitmap> > owned;
    std::vector<lay::Bitmap *> bitmaps;
    std::vector<lay::ViewOp> ops;

    for (int i = pick (1, 4); i > 0; --i) {
      Plane p;
      p.color = tl::color_t (rnd () & 0xffffff);
      p.shape = pick (0, 2) == 0 ? lay::ViewOp::Cross : lay::ViewOp::Rect;
      p.width = p.shape == lay::ViewOp::Cross ? pick (2, 40) : pick (1, 20);
      owned.emplace_back (new lay::Bitmap (w, h, 1.0, 1.0));
      for (int n = pick (0, 4); n > 0; --n) {
        //  the borders matter most
        const int x = pick (0, 3) == 0 ? (pick (0, 1) ? w - 1 : 0) : pick (0, w - 1);
        const int y = pick (0, 3) == 0 ? (pick (0, 1) ? h - 1 : 0) : pick (0, h - 1);
        for (int k = 0, length = pick (1, 40); k < length && x + k < w; ++k) {
          p.points.push_back (std::make_pair (x + k, y));
          owned.back ()->scanline (y) [(x + k) / 32] |= 1u << ((x + k) % 32);
        }
      }
      bitmaps.push_back (owned.back ().get ());
      ops.push_back (lay::ViewOp (p.color, lay::ViewOp::Copy, 0, 0, 0, p.shape, p.width));
      planes.push_back (p);
    }

    const tl::color_t background = transparent ? 0 : 0xff123456;
    std::vector<tl::color_t> expected (size_t (w) * h, background);
    for (auto p = planes.begin (); p != planes.end (); ++p) {
      const int size = std::min (p->width, p->shape == lay::ViewOp::Cross ? 31 : 15);
      //  a pixel shows what lies up to a to the right and above, and up to b to the left and below
      const int a = (size - 1) / 2, b = size - 1 - a;
      const int bar = std::max (std::min (6, p->width / 9), 1), ba = (bar - 1) / 2, bb = bar - 1 - ba;
      for (auto q = p->points.begin (); q != p->points.end (); ++q) {
        for (int dy = -b; dy <= a; ++dy) {
          for (int dx = -a; dx <= b; ++dx) {
            const bool in_bar = (dx >= -ba && dx <= bb) || (dy >= -bb && dy <= ba);
            const int x = q->first + dx, y = q->second + dy;
            if (x >= 0 && x < w && y >= 0 && y < h && (p->shape == lay::ViewOp::Rect || in_bar)) {
              expected [size_t (y) * w + x] = 0xff000000 | p->color;
            }
          }
        }
      }
    }

    tl::PixelBuffer image (w, h);
    image.set_transparent (transparent);
    image.fill (background);
    lay::bitmaps_to_image (ops, bitmaps, dither, styles, 1.0, &image, w, h, false, 0);

    for (int y = 0; y < h; ++y) {
      const tl::color_t *line = image.scan_line (h - 1 - y);
      for (int x = 0; x < w; ++x) {
        drawn += expected [size_t (y) * w + x] != background;
        if (line [x] != expected [size_t (y) * w + x]) {
          fprintf (stderr, "round %d (%dx%d): pixel %d,%d is %08x, not %08x\n", round, w, h, x, y, line [x], expected [size_t (y) * w + x]);
          return 1;
        }
      }
    }

  }

  printf ("Wide marks: 400 images, %ld marked pixels as defined\n", drawn);
  return drawn > 10000 ? 0 : 1;
}
