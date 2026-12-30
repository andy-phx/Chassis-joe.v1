"""Build the page the server serves, from the canvas page as it runs in Claude.

Input:  ../../chassis-canvas/chassis-canvas.html (the live canvas, byte for byte)
Output: dist/index.html, dist/login.html, dist/static/*

Three changes are made, and the canvas code itself is not edited:
1. chassis-client.js is loaded first, so the canvas talks to the Chassis server.
2. The four libraries are served from this server (run `npm install` first), not a CDN.
3. Scripts written inside the page are moved into files, so the server can forbid inline scripts.
"""
import hashlib
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent.parent / "chassis-canvas" / "chassis-canvas.html"
LIBRARIES = {
    "https://cdn.jsdelivr.net/npm/react@18.3.1/umd/react.production.min.js": "react/umd/react.production.min.js",
    "https://cdn.jsdelivr.net/npm/react-dom@18.3.1/umd/react-dom.production.min.js": "react-dom/umd/react-dom.production.min.js",
    "https://cdn.jsdelivr.net/npm/@xyflow/react@12.12.1/dist/umd/index.js": "@xyflow/react/dist/umd/index.js",
    "https://cdn.jsdelivr.net/npm/@dagrejs/dagre@3.1.3/dist/dagre.min.js": "@dagrejs/dagre/dist/dagre.min.js",
}


def build(source=SOURCE, out=HERE / "dist"):
    page = Path(source).read_text(encoding="utf-8")
    static = out / "static"
    if out.exists():
        shutil.rmtree(out)
    (static / "vendor").mkdir(parents=True)

    for url, module_path in LIBRARIES.items():
        if url not in page:
            sys.exit(f"The canvas page no longer loads {url}. Update LIBRARIES in build.py.")
        library = HERE / "node_modules" / module_path
        if not library.is_file():
            sys.exit(f"Missing {library}. Run `npm install` in {HERE} first.")
        name = module_path.replace("/", "_").replace("@", "")
        shutil.copyfile(library, static / "vendor" / name)
        page = page.replace(url, f"/static/vendor/{name}")
    if "cdn.jsdelivr.net" in page:
        sys.exit("The canvas page loads a library this build does not know about.")

    count = 0

    def externalize(match):
        nonlocal count
        code = match.group(1)
        digest = hashlib.sha256(code.encode()).hexdigest()[:10]
        count += 1
        (static / f"canvas-{count}-{digest}.js").write_text(code, encoding="utf-8")
        return f'<script src="/static/canvas-{count}-{digest}.js"></script>'

    page = re.sub(r"<script>(.*?)</script>", externalize, page, flags=re.S)
    if re.search(r"<script(?![^>]*\bsrc=)", page):
        sys.exit("An inline script was left in the page.")
    first = page.index("<script")
    page = page[:first] + '<script src="/static/chassis-client.js"></script>\n' + page[first:]

    shell = ('<!doctype html>\n<html lang="en">\n<head>\n<meta charset="utf-8">\n'
             '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">\n')
    head_end = page.index("<a class=\"skip\"") if '<a class="skip"' in page else page.index("<div id=\"root\"")
    document = shell + page[:head_end] + "</head>\n<body>\n" + page[head_end:] + "\n</body>\n</html>\n"
    (out / "index.html").write_text(document, encoding="utf-8")
    for name in ("login.html", "manage.html", "builder.html"):
        shutil.copyfile(HERE / name, out / name)
    for name in ("login.js", "manage.js", "builder.js", "chassis-client.js", "pages.css"):
        shutil.copyfile(HERE / name, static / name)
    return out, count


if __name__ == "__main__":
    folder, scripts = build()
    print(f"Built {folder} ({scripts} page scripts moved into files)")
