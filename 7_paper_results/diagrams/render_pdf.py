"""Render page 1 of a PDF to PNG (for visual review) and report its physical size."""
import sys
import pymupdf

pdf, png = sys.argv[1], sys.argv[2]
dpi = int(sys.argv[3]) if len(sys.argv) > 3 else 200
page_no = int(sys.argv[4]) if len(sys.argv) > 4 else 0
doc = pymupdf.open(pdf)
page = doc[page_no]
pix = page.get_pixmap(dpi=dpi)
pix.save(png)
print("preview %s  %dx%d px  size %.2f x %.2f in  (pages: %d)" % (
    png, pix.width, pix.height, page.rect.width / 72, page.rect.height / 72, doc.page_count))
