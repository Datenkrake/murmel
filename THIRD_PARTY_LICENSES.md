# Third-party licenses

Brepper itself is under the GNU Affero General Public License 3.0 or later
(see LICENSE). It builds on the work of others, named here.

## Speech recognition model: Parakeet (primeLine)

Brepper downloads the speech recognition model
[flozen1981/parakeet-primeline-onnx](https://huggingface.co/flozen1981/parakeet-primeline-onnx),
an ONNX conversion of [primeline/parakeet-primeline](https://huggingface.co/primeline/parakeet-primeline)
by primeLine AI, a German fine-tune of NVIDIA's Parakeet TDT. All three are
licensed under [Creative Commons Attribution 4.0 International (CC BY 4.0)](https://creativecommons.org/licenses/by/4.0/).
The model is used as published; Brepper does not change it.

## Programs and libraries

| Part | License |
|---|---|
| [PyQt6](https://www.riverbankcomputing.com/software/pyqt/) (windows) | GPL v3 |
| [Qt 6](https://www.qt.io/) | LGPL v3 |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (runs the speech model) | Apache 2.0 |
| [ONNX Runtime](https://github.com/microsoft/onnxruntime) | MIT |
| [NumPy](https://numpy.org/) | BSD 3-Clause |
| [pynput](https://github.com/moses-palmer/pynput) | LGPL v3 |
| [Space Grotesk](https://github.com/floriankarsten/space-grotesk) (heading font) | SIL Open Font License 1.1 (fonts/OFL.txt) |

Each keeps its own license; its full text comes with the package it is
installed from.
