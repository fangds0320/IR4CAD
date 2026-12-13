# Third-party sources

IR4CAD is an independent implementation. WHUCAD parsing formulas and command definitions were
checked against `fazhihe/WHUCAD` revision `87c85a74d233115b85a4aaef95b5b301038d6025`,
`cadlib/macro.py`, `cadlib/CAD_Class.py`, `cadlib/Geometry_utils.py`, and `cadlib/Catia_utils.py`.

WHUCAD: https://github.com/fazhihe/WHUCAD (MIT; copyright 2025 Rubin Fan).
Data downloads preserve upstream relative paths and SHA-256 checksums in a local manifest.
Small downloaded samples in `data/` are ignored by Git; the downloader retrieves them explicitly.
Do not redistribute the full dataset without checking the upstream dataset terms.

CadQuery (Apache-2.0), FreeCAD (LGPL and component licenses), OCCT (LGPL with exception)
are third-party runtimes, not relicensed by IR4CAD. FreeCAD portable runtime is local-only in `.tools/`.
See the license files distributed with each runtime.

## WHUCAD license

MIT License

Copyright (c) 2025 Rubin Fan

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
