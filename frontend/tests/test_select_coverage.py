"""Keep every visible choice control on the shared UiSelect implementation."""
import re
import unittest
from pathlib import Path


class SelectCoverageTests(unittest.TestCase):
    def test_native_selects_only_exist_inside_shared_component(self):
        source = Path(__file__).resolve().parents[1] / "src"
        remaining = []
        for path in source.rglob("*.vue"):
            if path == source / "components" / "UiSelect.vue":
                continue
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r"<select\b", text):
                line = text.count("\n", 0, match.start()) + 1
                remaining.append(f"{path.relative_to(source)}:{line}")
        self.assertEqual(remaining, [], "请将这些原生下拉框改为 UiSelect")


if __name__ == "__main__":
    unittest.main()
