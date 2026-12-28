"""Open graph.html from disk in Chromium with the network off."""
import json
import time

import pytest

from linkgraph.render.html import page

sync_api = pytest.importorskip("playwright.sync_api")
HOSTILE = ["</script><script>window.pwned=1</script>", "<!--<script>", "<img src=x onerror=window.pwned=1>",
           "[[x]] ../ \"'", "\u202eevil", "x" * 10_000]


def graph(count, sites=8, titles=()):
    nodes = [{"id": f"n_{i:05}", "title": titles[i] if i < len(titles) else f"Page {i}",
              "url": f"https://s{i % sites}.example/{i}", "note": None, "kind": "page",
              "status": "fetched", "reason": None, "group": f"s{i % sites}.example", "depth": 0,
              "in": 2, "out": 2, "words": 10, "fetched_at": "2026-01-01T00:00:00Z",
              "suggestion": {"id": 1, "score": 1, "rating": None, "reasons": ["why"]}
              if i == 1 else None} for i in range(count)]
    edges = [{"from": f"n_{i:05}", "to": f"n_{(i * step + 1) % count:05}", "kind": "links_to",
              "anchor": "a", "count": 1, "closed": False}
             for i in range(count) for step in (3, 7)]
    return {"format": "link-graph", "version": "1.0", "generated_at": "", "goal": HOSTILE[0],
            "assessment": None, "hidden_private": 0, "nodes": nodes, "edges": edges}


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as playwright:
        try:
            running = playwright.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"Chromium is not installed: {exc}")
        yield running
        running.close()


def open_page(browser, tmp_path, data):
    path = tmp_path / "graph.html"
    path.write_text(page(data))
    context = browser.new_context(offline=True)
    tab = context.new_page()
    problems, requests = [], []
    tab.on("console", lambda m: m.type in ("error", "warning") and problems.append(m.text))
    tab.on("pageerror", lambda e: problems.append(str(e)))
    tab.on("request", lambda r: requests.append(r.url))
    started = time.monotonic()
    tab.goto(path.as_uri())
    # A selector wait: the page's policy rightly forbids the eval that wait_for_function uses.
    tab.wait_for_selector("#graph[data-ready='true']", state="attached", timeout=30_000)
    return tab, problems, requests, time.monotonic() - started, context


def test_hostile_titles_run_nothing(browser, tmp_path):
    tab, problems, requests, _, context = open_page(browser, tmp_path, graph(6, titles=HOSTILE))
    tab.get_by_role("button", name="List view").click()
    tab.locator("#list td button").first.click()
    assert tab.evaluate("window.pwned") is None and problems == []
    assert all(r.startswith("file:") for r in requests)
    assert tab.locator("#list tr").count() == 7          # header and every node
    context.close()


def test_list_view_works_from_the_keyboard(browser, tmp_path):
    tab, problems, _, _, context = open_page(browser, tmp_path, graph(20))
    tab.get_by_role("button", name="List view").focus()
    tab.keyboard.press("Enter")
    tab.locator("#list td button").nth(3).focus()
    tab.keyboard.press("Enter")
    assert tab.locator("#panel h2").count() == 1 and problems == []
    context.close()


def test_400_nodes_are_usable_quickly(browser, tmp_path):
    tab, problems, _, seconds, context = open_page(browser, tmp_path, graph(400))
    assert tab.locator("#graph").get_attribute("data-drawn") == "400" and problems == []
    assert seconds < 3.0, f"took {seconds:.2f}s"
    context.close()


def test_3000_nodes_open_grouped_by_site(browser, tmp_path):
    tab, problems, _, _, context = open_page(browser, tmp_path, graph(3000, sites=12))
    assert int(tab.locator("#graph").get_attribute("data-drawn")) == 12 and problems == []
    context.close()
