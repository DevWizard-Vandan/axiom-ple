"""Render a named drawing page in the task container; no network calls."""
import pathlib
import shutil
import subprocess
import sys


def render(source, page, output):
    p = pathlib.Path(source)
    if not p.is_file():
        raise ValueError("drawing not found")
    if not 1 <= page <= 10000:
        raise ValueError("page must be 1-based")
    if p.suffix.lower() == ".pdf":
        try:
            import fitz
        except ImportError:
            if not shutil.which("pdftoppm"):
                raise RuntimeError("no PyMuPDF or pdftoppm in this task")
            prefix = str(pathlib.Path(output).with_suffix(""))
            subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page), "-singlefile",
                            "-scale-to", "2000", "-jpeg", str(p), prefix], check=True, timeout=50)
            return
        with fitz.open(str(p)) as doc:
            if page > len(doc):
                raise ValueError("PDF page out of range")
            pg = doc[page - 1]
            scale = min(5.0, 2000 / max(pg.rect.width, pg.rect.height))
            pg.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).save(output)
    else:
        from PIL import Image
        with Image.open(p) as im:
            if page != 1:
                im.seek(page - 1)
            im.thumbnail((2000, 2000))
            im.convert("RGB").save(output, "JPEG", quality=88)


if __name__ == "__main__":
    render(sys.argv[1], int(sys.argv[2]), sys.argv[3])
