from linkgraph.model import Fetched, Limits
from linkgraph.worker import extract, extract_here

PAGE = b"""<!doctype html><html><head><title>Guide</title>
<meta name="description" content="About limits"><base href="/docs/">
<link rel="canonical" href="guide"></head><body>
<nav><a href="home">Home menu</a></nav>
<main><h2>Rate limits</h2><p>Read the <a href="limits">limits page</a>. Then stop.</p>
<ul><li><a href="https://other.org/x" rel="nofollow">Other</a></li></ul>
<p>Evil [[Secret note]] %%hidden%% &lt;script&gt;x&lt;/script&gt; &lt;% tp.file %&gt;</p>
<img src="/t.gif" alt="pixel"><a href="javascript:alert(1)">run</a>
<pre class="language-dataviewjs"><code>dv.run()</code></pre>
<p><code>= this.file</code> &lt;!-- linkgraph:end --&gt;</p></main>
<footer><a href="/terms">Terms</a></footer></body></html>"""


def run(body=PAGE, url="https://e.com/start/page"):
    return extract_here(Fetched(url, url, body=body, mime="text/html"), Limits())


def test_menu_links_are_kept_although_menu_text_is_removed():
    document = run()
    by_anchor = {x.anchor: x for x in document.links}
    assert by_anchor["Home menu"].position == "nav" and "Home menu" not in document.markdown
    assert by_anchor["Terms"].position == "footer"
    assert by_anchor["Other"].position == "list" and by_anchor["Other"].nofollow
    assert by_anchor["limits page"].position == "body"
    assert by_anchor["limits page"].section == "Rate limits"
    assert by_anchor["limits page"].context == "Read the limits page."
    assert "run" not in by_anchor


def test_relative_links_use_the_base_href_and_final_url():
    document = run()
    assert "https://e.com/docs/limits" in [x.url for x in document.links]
    assert document.canonical == "https://e.com/docs/guide"
    assert (document.title, document.description) == ("Guide", "About limits")


def test_note_is_inert():
    text = run().markdown
    assert "![" not in text and "[image: pixel](https://e.com/t.gif)" in text
    assert "[[" not in text and "%%" not in text and "<script" not in text and "<%" not in text
    assert "```dataviewjs" not in text and "```\u2060dataviewjs" in text
    assert "`= this.file`" not in text
    assert "<!-- linkgraph:" not in text
    assert "javascript:" not in text


def test_link_wording_is_not_counted_as_page_knowledge():
    assert "limits page" not in run().body_without_links


def test_login_and_script_signals():
    warnings = run(b"<form><input type=PASSWORD></form><script></script>").warnings
    assert {"password_field", "has_script"} <= set(warnings)


def test_deep_nesting_does_not_crash():
    body = b"<div>" * 3000 + b"deep" + b"</div>" * 3000
    assert "deep" in run(body).markdown


def test_child_process_gives_the_same_result():
    fetched = Fetched("https://e.com/a", "https://e.com/a", body=PAGE, mime="text/html")
    assert extract(fetched, Limits()) == extract_here(fetched, Limits())
