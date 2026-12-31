from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(p):
    return (ROOT / p).read_text()


def test_four_hubs_grouped_drawer():
    nav = read("assets/site-nav.js")
    for x in [
        "label: 'Play'",
        "label: 'The Map'",
        "label: 'Players'",
        "label: 'Learn'",
        "hub: 'Play'",
        "explore-group",
    ]:
        assert x in nav
    assert "12,966 seasons</span>" not in nav


def test_home_one_primary_today_three_board():
    h = read("index.html")
    assert "Today&rsquo;s three" in h
    assert "board itself" in h
    assert "All cabinets" not in h


def test_play_first_and_coach_easy():
    assert "setTimeout(openOnboard" not in read("assets/play-engine.js")
    d = read("draft-night.html")
    assert 'data-coach="youth"' in d
    assert "easy-words" in d
    assert "print-lineup" in d


def test_footer_quiet():
    h = read("index.html")
    foot = h[h.find("footer:stamped") :]
    assert foot.count("<a href=") <= 7
