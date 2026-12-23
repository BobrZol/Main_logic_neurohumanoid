"""Offline SFace gallery preparation. Merging existing NPZ files needs only NumPy."""
import argparse
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np


def load_gallery(path):
    with np.load(path, allow_pickle=False) as data:
        if set(data.files) != {"names", "embeddings"}:
            raise ValueError(f"{path}: expected names and embeddings")
        names, rows = data["names"], data["embeddings"]
    if names.ndim != 1 or names.dtype.kind != "U" or not len(names):
        raise ValueError(f"{path}: expected a nonempty array of Unicode labels")
    if rows.shape != (len(names), 128) or rows.dtype != np.float32:
        raise ValueError(f"{path}: expected one 128-dimensional float32 SFace vector per label")
    if not np.isfinite(rows).all() or np.any(np.linalg.norm(rows, axis=1) == 0):
        raise ValueError(f"{path}: invalid SFace vector")
    return names, rows


def from_photos(root, models):
    import cv2
    from face_rec import FaceEngine, FaceRecConfig
    from g1_face_rec.observations import recognition_frame

    engine = FaceEngine(FaceRecConfig.create(
        models_dir=models, faces_db_path=None, auto_download=False))
    names, rows = [], []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or folder.name.startswith("."):
            continue
        label = folder.name.strip()
        if not label or label in names:
            raise ValueError(f"Empty or duplicate label in {folder}")
        photos = sorted(p for p in folder.iterdir()
                        if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png"})
        if not photos:
            raise ValueError(f"No photos in {folder}")
        for photo in photos:
            image = cv2.imread(str(photo), cv2.IMREAD_COLOR | cv2.IMREAD_IGNORE_ORIENTATION)
            if image is None:
                raise ValueError(f"Cannot decode {photo}")
            frame = recognition_frame(image)
            faces = engine.vision.detect(frame).accepted
            if len(faces) != 1:
                raise ValueError(f"{photo}: expected one accepted face, got {len(faces)}")
            rows.append(engine.vision.extract_embedding(frame, faces[0]))
            names.append(label)
    if not rows:
        raise ValueError(f"No reference images in {root}")
    return np.asarray(names), np.asarray(rows, dtype=np.float32)


def save_new(output, names, rows):
    # Verify a private temporary file before publishing it. link never replaces a database.
    with NamedTemporaryFile(dir=output.parent, suffix=".npz") as tmp:
        np.savez(tmp, names=names, embeddings=rows)
        tmp.flush()
        saved_names, saved_rows = load_gallery(tmp.name)
        if not np.array_equal(saved_names, names) or not np.array_equal(saved_rows, rows):
            raise ValueError("Gallery verification failed")
        os.link(tmp.name, output)


def merge(base, addition):
    original_labels, original_rows = load_gallery(base)
    new_labels, new_rows = load_gallery(addition)
    if set(original_labels) & set(new_labels):
        raise ValueError("The two galleries share labels. Check the source before merging.")
    return np.concatenate([original_labels, new_labels]), np.vstack([original_rows, new_rows])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--photos", type=Path, help="One subdirectory per person")
    source.add_argument("--base", type=Path, help="Original SFace NPZ")
    parser.add_argument("--models-dir", type=Path)
    parser.add_argument("--add", type=Path, help="SFace NPZ with additional labels")
    parser.add_argument("--output", type=Path, required=True, help="New file, never overwritten")
    args = parser.parse_args()
    if args.photos and (not args.models_dir or args.add):
        parser.error("--photos requires --models-dir and cannot use --add")
    if args.base and (not args.add or args.models_dir):
        parser.error("--base requires --add and cannot use --models-dir")
    try:
        names, rows = (from_photos(args.photos, args.models_dir) if args.photos
                       else merge(args.base, args.add))
        save_new(args.output, names, rows)
    except (ValueError, OSError, RuntimeError) as exc:
        parser.error(str(exc))
    print(f"Saved {len(rows)} SFace vectors for {len(set(names))} labels to {args.output}")


if __name__ == "__main__":
    main()
