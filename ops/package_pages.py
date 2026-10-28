"""Package only public frontend assets and existing demo fixtures for Pages.

Run after an Emscripten build with ARGUS_PAGES_PREVIEW=ON. No backend,
credentials, collector output or database files are included.
"""
import json
import shutil
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    web = root / "frontend" / "web"
    output = root / "_site"
    # Fail before producing an incomplete upload.
    assert (web / "app.wasm").read_bytes()[:4] == b"\0asm", "Missing/invalid WASM build"
    assert (web / "app.js").stat().st_size > 0, "Missing JavaScript loader"
    output.mkdir(exist_ok=True)
    for name in ("app.js", "app.wasm", "styles.css", "archive.js", "archive.css", "bootstrap.js"):
        shutil.copy2(web / name, output / name)
    for name in ("icons", "report-templates"):
        shutil.copytree(web / name, output / name, dirs_exist_ok=True)
    html = (web / "index.html").read_text(encoding="utf-8")
    html = html.replace('href="/styles.css"', 'href="./styles.css"')
    html = html.replace('src="/app.js"', 'src="./app.js"')
    for asset in ("archive.css", "archive.js", "bootstrap.js"):
        html = html.replace('"/' + asset + '"', '"./' + asset + '"')
    (output / "index.html").write_text(html, encoding="utf-8")
    (output / ".nojekyll").touch()
    fixture_dir = output / "fixtures"
    fixture_dir.mkdir(exist_ok=True)
    for source in (root / "fixtures").glob("*.json"):
        json.loads(source.read_text(encoding="utf-8"))
        shutil.copy2(source, fixture_dir / source.name)
    comments = json.loads((fixture_dir / "comments.json").read_text(encoding="utf-8"))
    posts = json.loads((fixture_dir / "posts.json").read_text(encoding="utf-8"))
    comments["posts"] = posts["posts"]
    (fixture_dir / "comments-with-posts.json").write_text(
        json.dumps(comments, ensure_ascii=False), encoding="utf-8")
    print(f"Pages site ready: {sum(1 for f in output.rglob('*') if f.is_file())} files")


if __name__ == "__main__":
    main()
