import bpy
import pytest
from blend_helper import delete_everything


@pytest.fixture
def load(tmp_path):
    """Return a function that writes a scene and imports it."""
    delete_everything()

    def run(*items, version=3, frame=0, **options):
        lines = ["LWSC", str(version), "", "FirstFrame 0", "LastFrame 60"]
        lines += [f"CurrentFrame {frame}", "FramesPerSecond 30", "", *items]
        path = tmp_path / "test.lws"
        path.write_text("\n".join(lines) + "\n")
        assert bpy.ops.import_scene.lws(filepath=str(path), **options) == {"FINISHED"}
        return bpy.data.collections["test"].objects

    yield run
    delete_everything()
