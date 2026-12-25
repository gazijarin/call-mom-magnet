# license

copyright (c) 2026 gazi ([gazijarin](https://github.com/gazijarin))

**short version: make one for yourself, change it, share it. don't sell her.**

different parts have different licenses:

| part | license | can you sell it? |
| --- | --- | --- |
| the character, the art, the pictures, the readme and the case: `art/`, `board/art/` (except `font.bin`), `docs/`, `case/`, `README.md` | [cc by-nc-sa 4.0](LICENSES/CC-BY-NC-SA-4.0.txt) | no |
| the tools: `setup/*.py`, `build/`, `tests/` | [polyform noncommercial 1.0.0](LICENSES/PolyForm-Noncommercial-1.0.0.txt) | no |
| the board code: `board/code.py`, `board/epd.py` | [gpl 3.0](LICENSES/GPL-3.0.txt), version 3 only | yes, if you share the source under the same license |
| adafruit's libraries: `board/lib/` | [mit](LICENSES/MIT.txt) | yes |

`setup/mom-fs.img` is all the `board/` files packed together. each file inside keeps its own license.

if you share the art, pictures or case, credit gazi, link to this repo, say what you changed, and use the same license.

Required Notice: Copyright 2026 gazi (https://github.com/gazijarin/call-mom-magnet)

## things made by other people

- `board/epd.py` is a python driver adapted in december 2026 from [GxEPD2](https://github.com/ZinggJM/GxEPD2) by jean-marc zingg (gpl 3.0). its 4-gray settings come from adafruit's display driver (mit).
- `board/art/font.bin` is drawn from the dejavu sans mono font, which has [its own free license](https://dejavu-fonts.github.io/License.html).

none of this comes with a warranty. see each license for the full terms.

want to use it commercially? ask gazi first.
