"""Use artificial vectors. No production face database is needed for these tests."""
import numpy as np
import pytest

from g1_face_rec.gallery import load_gallery, merge, save_new


def test_merge_keeps_all_rows_and_long_labels_without_overwriting(tmp_path):
    base, addition, combined = (tmp_path / name for name in ("old.npz", "new.npz", "out.npz"))
    rows = np.eye(4, 128, dtype=np.float32)
    labels = ["A", "A", "Б", "Длинная метка с пробелами"]
    save_new(base, np.array(labels[:2]), rows[:2])
    save_new(addition, np.array(labels[2:]), rows[2:])
    save_new(combined, *merge(base, addition))
    actual, vectors = load_gallery(combined)
    assert actual.tolist() == labels
    np.testing.assert_array_equal(vectors, rows)
    assert combined.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        save_new(base, actual, vectors)
    assert load_gallery(base)[0].tolist() == labels[:2]
    with pytest.raises(ValueError, match="share labels"):
        merge(combined, addition)


@pytest.mark.parametrize("rows", [
    np.ones((1, 512), dtype=np.float32),
    np.ones((2, 128), dtype=np.float32),
    np.zeros((1, 128), dtype=np.float32),
    np.full((1, 128), np.nan, dtype=np.float32),
])
def test_invalid_gallery_is_not_published(tmp_path, rows):
    target = tmp_path / "out.npz"
    with pytest.raises(ValueError):
        save_new(target, np.array(["Test"]), rows)
    assert not target.exists()
