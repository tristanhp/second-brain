"""Second Brain: fast capture, hybrid retrieval and answers with verified sources."""

import os

# The official onnxruntime builds send usage telemetry to Microsoft by default. This process
# holds private notes, so it is switched off, and it must be before onnxruntime is imported.
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

__version__ = "0.1.0"
