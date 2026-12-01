"""2026-11-28: the about page is one sentence plus links to the files that hold the rules. Models, dollar
amounts, counts and prompt text live in those files (prompts.yaml, fields.py) and must not be copied here."""
import re

from solicitations import site
from solicitations.config import CONFIG


def _main(tmp_path):
    out = tmp_path / "dist"
    site.build(site.load_posts(), out)
    html = (out / "about.html").read_text()
    return html[html.index("<main>"):html.index("</main>")]


def test_about_page_hard_codes_nothing_that_drifts(tmp_path):
    main = _main(tmp_path)
    text = re.sub(r"<[^>]+>", " ", main)
    assert "claude-" not in main.lower()
    assert not re.search(r"\$\s?\d", text)
    assert not re.search(r"\d", text), "no numbers (counts, thresholds, dates) on the about page"
    for name, stage in CONFIG.items():
        if name == "text" or "model" not in stage:   # plain: is word lists, not a model stage
            continue
        assert str(stage["model"]) not in main
        for key in ("prompt", "voice"):
            for line in str(stage.get(key, "")).splitlines():
                if len(line.strip()) > 40:
                    assert line.strip()[:40] not in text


def test_about_page_links_each_step(tmp_path):
    main = _main(tmp_path)
    for name in ("weekly.py", "digest.py", "prompts.yaml", "fields.py", "check.py"):
        assert f"{site.PROJECT_URL}/blob/main/src/solicitations/{name}" in main
    assert site.DATASET_URL in main and site.SAM_DATA_URL.replace("&", "&amp;") in main
