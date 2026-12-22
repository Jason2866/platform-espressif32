import ast
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "builder" / "frameworks"))
from component_manager import LibraryIgnoreHandler


class FakeEnvironment:
    def __init__(self, ignored, lib_deps=None):
        self.options = {"lib_ignore": ignored, "lib_deps": lib_deps or []}

    def GetProjectOption(self, name, default=None):
        return self.options.get(name, default)

    def subst(self, value):
        return "arduino" if value == "$PIOFRAMEWORK" else value


class TestLibraryIgnoreHandler(unittest.TestCase):
    """lib_ignore only changes the build script with custom_remove_include."""

    components = ("espressif__esp-dsp", "bt", "esp_wifi", "custom_component",
                  "custom_component_extra", "esp_system")

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.build_file = self.directory / "pioarduino-build.py"
        entries = "".join(
            f'    join(FRAMEWORK_SDK_DIR, "esp32c6", "include", "{name}", "include"),\n'
            for name in self.components
        )
        self.original = f'env.Append(CPPPATH=[\n{entries}], LIBS=["-lbt", "-lcustom_component"])\n'
        self.build_file.write_text(self.original, encoding="utf-8")

    def process(self, ignored, enabled=True, lib_deps=None, framework_dir=None):
        config = SimpleNamespace(
            env=FakeEnvironment(ignored, lib_deps), arduino_libs_mcu=str(self.directory),
            arduino_framework_dir=framework_dir, mcu="esp32c6", custom_remove_include=enabled,
        )
        logger = SimpleNamespace(log_change=lambda message: None)
        handler = LibraryIgnoreHandler(config, logger)
        handler.handle_lib_ignore()
        result = self.build_file.read_text(encoding="utf-8")
        ast.parse(result)
        return result

    def assert_removed(self, result, *removed):
        for name in self.components:
            with self.subTest(component=name):
                if name in removed:
                    self.assertNotIn(f'"include", "{name}"', result)
                else:
                    self.assertIn(f'"include", "{name}"', result)
        self.assertIn('LIBS=["-lbt", "-lcustom_component"]', result)

    def test_does_nothing_unless_enabled(self):
        self.assertEqual(self.process(["dsp", "BLE"], enabled=False), self.original)
        self.assertFalse((self.directory / "pioarduino-build.py.esp32c6").exists())

    def test_removes_only_selected_component_includes(self):
        cases = {
            "dsp": "espressif__esp-dsp",
            "BLE": "bt",
            "BluetoothSerial": "bt",
            "custom_component": "custom_component",
        }
        for library, component in cases.items():
            with self.subTest(library=library):
                self.build_file.write_text(self.original, encoding="utf-8")
                self.assert_removed(self.process([library]), component)

    def test_ignores_multiple_libraries_case_insensitively(self):
        self.assert_removed(self.process(["DSP", "bLe", "Custom_Component"]),
                            "espressif__esp-dsp", "bt", "custom_component")

    def test_protects_critical_components(self):
        self.assertEqual(self.process(["esp_system"]), self.original)

    def test_keeps_bluetooth_when_lib_deps_need_it(self):
        self.assert_removed(self.process(["BLE", "dsp"], lib_deps=["h2zero/NimBLE-Arduino"]),
                            "espressif__esp-dsp")

    def test_maps_arduino_core_libraries_by_name_and_directory(self):
        library = self.directory / "framework" / "libraries" / "WiFi"
        library.mkdir(parents=True)
        (library / "library.properties").write_text("name=Alternate WiFi Name\n", encoding="utf-8")
        for name in ("WiFi", "Alternate WiFi Name"):
            with self.subTest(name=name):
                self.build_file.write_text(self.original, encoding="utf-8")
                result = self.process([name], framework_dir=str(self.directory / "framework"))
                self.assert_removed(result, "esp_wifi")

    def test_handles_path_forms_and_preserves_unrelated_options(self):
        self.build_file.write_text('''env.Append(
    CPPPATH=[
        join(SDK, "include", "esp-idf", "espressif__esp_matter"),
        join(
            SDK, 'include', 'esp_matter', 'data_model'
        ),
        Path(SDK) / "include" / "Matter" / "src",
        "/sdk/include/espressif__esp_matter/connectedhomeip/src",
        join(SDK, "include", "esp_matter_extra"), join(SDK, "include", "esp_system"),
    ],
    OTHER=[join(SDK, "include", "esp_matter")],
)
''', encoding="utf-8")
        result = self.process(["Matter"])
        tree = ast.parse(result)
        cpppath = next(node.value for node in ast.walk(tree)
                       if isinstance(node, ast.keyword) and node.arg == "CPPPATH")
        self.assertEqual(len(cpppath.elts), 2)
        self.assertIn('"esp_matter_extra"', result)
        self.assertIn('OTHER=[join(SDK, "include", "esp_matter")]', result)


if __name__ == "__main__":
    unittest.main()
