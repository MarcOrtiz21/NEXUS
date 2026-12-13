"""Guardas de presentación: sin dependencia del SDK ni de la sesión gráfica."""
import re
import unittest
from pathlib import Path


SOURCES = Path(__file__).resolve().parents[1] / "native" / "Sources" / "NEXUS"


class NativeAccessibilityTests(unittest.TestCase):
    def test_explanations_use_accessible_caption_and_variations_use_one_formatter(self):
        offenders = []
        for path in sorted(SOURCES.glob("*.swift")):
            for i, line in enumerate(path.read_text().splitlines(), 1):
                if (re.search(r"\.font\(\.caption2?\b|\.system\(size:\s*(?:[0-9]|10)(?:[,.]|\))", line)
                        or re.search(r'String\(format: "[^"]*%\+', line)):
                    offenders.append(f"{path.name}:{i}")
        self.assertFalse(offenders, f"Revisar tipografía o formato en: {offenders[:8]}")

    def test_muted_on_card_reaches_aa(self):
        theme = (SOURCES / "Theme.swift").read_text()
        def luminance(name):
            match = re.search(
                rf"static let {name} = Color\(red: ([.\d]+), green: ([.\d]+), blue: ([.\d]+)\)", theme
            )
            self.assertIsNotNone(match)
            def linear(x):
                return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
            return sum(w * linear(float(v)) for w, v in zip((.2126, .7152, .0722), match.groups()))
        contrast = (luminance("muted") + 0.05) / (luminance("card") + 0.05)
        self.assertGreaterEqual(contrast, 4.5)

    def test_icon_only_controls_have_descriptions(self):
        self.assertTrue('.accessibilityLabel("Más acciones del gráfico")' in (SOURCES / "NexusCharts.swift").read_text(), "NexusCharts.swift")
        self.assertTrue(".accessibilityLabel(label)" in (SOURCES / "Theme.swift").read_text(), "Theme.swift")
        self.assertTrue(".accessibilityLabel(descending ?" in (SOURCES / "GoldResearchViews.swift").read_text(), "GoldResearchViews.swift")
