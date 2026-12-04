#!/usr/bin/env python3
"""Upscale opaque artwork with Upscayl and export it for print with ImageMagick."""

import argparse
import fcntl
from fnmatch import fnmatchcase
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


UPSCAYL_RESOURCES = Path("/Applications/Upscayl.app/Contents/Resources")
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg"}


def run(*command):
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def image_info(path):
    width, height, opaque = run(
        "magick", "identify", "-format", "%w %h %[opaque]", path
    ).split()
    return int(width), int(height), opaque.lower() == "true"


def export_image(source, output, args):
    width, height, opaque = image_info(source)
    if not opaque:
        raise ValueError("expected an opaque image")

    pixel_art = any(fnmatchcase(source.stem, pattern) for pattern in args.pixel_art)
    long_edge = max(width, height)
    target = min(long_edge * 4, args.long_edge)
    model = (args.pixel_art_model or args.ai) if pixel_art else args.ai

    with tempfile.TemporaryDirectory(prefix=".print-", dir=output) as folder:
        work = Path(folder)
        artwork = work / "upscayl.png"
        print(f"Upscaling {source.name} with {model}", flush=True)
        run(
            UPSCAYL_RESOURCES / "bin/upscayl-bin",
            "-i", source, "-o", artwork,
            "-m", UPSCAYL_RESOURCES / "models", "-n", model,
            "-z", "4", "-s", "4",
        )
        ai_width, ai_height = map(int, run("magick", "identify", "-ping", "-format", "%w %h", artwork).split())
        if (ai_width, ai_height) != (width * 4, height * 4):
            raise ValueError(f"unexpected Upscayl dimensions {ai_width}x{ai_height}")

        convert = [
            "magick", artwork, "-alpha", "off", "-colorspace", "sRGB",
            "-filter", "Mitchell", "-resize", f"{target}x{target}>",
            "-units", "PixelsPerInch", "-density", str(args.dpi),
        ]
        candidates = []
        if args.prefer_png or pixel_art:
            candidates.append(("png", ["-define", "png:compression-level=3"]))
        candidates.extend(
            ("jpg", ["-sampling-factor", "4:4:4", "-quality", str(quality)])
            for quality in (96, 93, 90, 87, 84)
        )
        for extension, encoding in candidates:
            candidate = work / f"art.{extension}"
            run(*convert, *encoding, candidate)
            size = candidate.stat().st_size
            if size <= args.max_bytes:
                destination = output / f"{source.stem}.{extension}"
                out_width, out_height, _ = image_info(candidate)
                if max(out_width, out_height) != target:
                    raise ValueError(f"unexpected export dimensions {out_width}x{out_height}")
                os.link(candidate, destination)
                print(f"{destination.name}  {out_width}x{out_height}  {size / 1e6:.2f} MB", flush=True)
                return
        raise ValueError("could not meet the byte limit while preserving dimensions and JPEG quality 84 or higher")


def export_batch(sources, output, args):
    errors = 0
    for source in sources:
        if any((output / f"{source.stem}.{ext}").exists() for ext in ("png", "jpg")):
            print(f"Skipped {source.name}: export already exists", flush=True)
            continue
        try:
            export_image(source, output, args)
        except (ValueError, OSError, subprocess.CalledProcessError) as error:
            detail = error.stderr.strip() if isinstance(error, subprocess.CalledProcessError) else str(error)
            print(f"Failed {source.name}: {detail}", flush=True)
            errors += 1
    return 1 if errors else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="folder containing JPG or PNG originals")
    parser.add_argument("--output", type=Path, help="default: upscaled-for-print under the source folder")
    parser.add_argument("--long-edge", type=int, default=10240, help="cap the neural output's long edge in pixels (default: 10240)")
    parser.add_argument("--dpi", type=int, default=150, help="print density metadata (default: 150)")
    parser.add_argument("--max-bytes", type=int, default=19_000_000)
    parser.add_argument("--pixel-art", action="append", default=[], metavar="STEM_GLOB",
                        help="prefer PNG and apply --pixel-art-model to matching stems; repeatable")
    parser.add_argument("--select", action="append", default=[], metavar="STEM_GLOB",
                        help="process only matching stems; repeatable")
    parser.add_argument("--prefer-png", action="store_true", help="try PNG before JPEG for every image")
    parser.add_argument("--ai", metavar="MODEL", default="high-fidelity-4x",
                        help="installed 4x Upscayl model (default: high-fidelity-4x)")
    parser.add_argument("--pixel-art-model", metavar="MODEL", help="alternate installed 4x model for --pixel-art matches")
    args = parser.parse_args()
    if not 1 <= args.long_edge <= 16384 or args.dpi < 1 or args.max_bytes < 1:
        parser.error("long edge must be 1–16384, and DPI and byte limit must be positive")
    if not shutil.which("magick"):
        parser.error("ImageMagick 7 (magick) is required")
    if not (UPSCAYL_RESOURCES / "bin/upscayl-bin").is_file():
        parser.error("the Upscayl app's bundled CLI was not found")
    for model in filter(None, (args.ai, args.pixel_art_model)):
        if Path(model).name != model or not all(
            (UPSCAYL_RESOURCES / "models" / f"{model}.{ext}").is_file()
            for ext in ("param", "bin")
        ):
            parser.error(f"the bundled Upscayl model {model!r} was not found")

    directory = args.directory.expanduser().resolve()
    if not directory.is_dir():
        parser.error(f"source folder does not exist: {directory}")
    output = args.output.expanduser().resolve() if args.output else directory / "upscaled-for-print"
    if output.resolve() == directory:
        parser.error("output must be separate from the source folder")
    sources = sorted(
        path for path in directory.iterdir()
        if path.is_file() and path.suffix.lower() in IMAGE_SUFFIXES
        and (not args.select or any(fnmatchcase(path.stem, pattern) for pattern in args.select))
    )
    if not sources:
        parser.error("no matching images")
    if len({path.stem.casefold() for path in sources}) != len(sources):
        parser.error("source stems must be unique")
    output.mkdir(parents=True, exist_ok=True)
    directory_fd = os.open(output, os.O_RDONLY)
    try:
        fcntl.flock(directory_fd, fcntl.LOCK_EX)
        return export_batch(sources, output, args)
    finally:
        os.close(directory_fd)


if __name__ == "__main__":
    raise SystemExit(main())
